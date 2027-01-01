"""TJ-6645: `tjs sanity` and `tjs find-missing-history` name the rows the run
left UNBOOKED that explain a difference before they advise a purchase or an
opening balance.
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib.unbooked_rows import account_rows, documents, naming, said
from _support import corp_projects as P
from _support.cli_inproc import inproc_let_go

KEY = 'row=q.csv:{}:0a1b2c3d4e5f6a7b'


class TestTheReports(unittest.TestCase):

    def _project(self, name, text, holdings):
        ran = P.run(self, {('margin', name): text})
        self.assertEqual(ran.code, 0, ran.said)
        (ran.root / 'holdings').mkdir()
        (ran.root / 'holdings' / 'margin_holdings.toml').write_text(''.join(
            f'[[holding]]\nsymbol = "{s}"\nquantity = {q}\n' for s, q in holdings.items()))
        return ran.root

    def _before(self, text, first, advice):
        self.assertIn(first, text)
        self.assertIn(advice, text)
        self.assertLess(text.index(first), text.index(advice))
        self.assertLessEqual(max(map(len, text[text.index(first):].split('\n\n')[0].splitlines())),
                             100)

    def test_a_questrade_exchange_with_one_leg(self):
        # 100 ZYQ.TO given up, the receipt in no export: 40 of the new sold.
        root = self._project(
            'q.csv', P.QT_HEAD + P.qt('2026-03-03', 'Buy', 'ZYQ.TO', 'ZYQ CORP', 30, -300, 10,
                                      'Trades')
            + P.qt('2026-06-02', 'MGR', 'ZXQ.TO', 'ZXQ INC SHRS RECEIVED THRU MERGER', 30,
                   act='Corporate actions')
            + P.qt('2026-09-02', 'Sell', 'ZXQ.TO', 'ZXQ INC', -20, 300, 15, 'Trades'),
            {'ZXQ.TO': 10})
        first = '! 1 row the run left UNBOOKED: book it before the advice below (ZXQ.TO)'
        _code, out, _err = inproc_let_go(root, 'sanity')
        self._before(out, first, 'a sale with no purchase in your files')
        self.assertIn("  margin q.csv:3 2026-06-02 action 'MGR' moves 30 ZXQ.TO", out)
        _code, out, _err = inproc_let_go(root, 'find-missing-history')
        self._before(out, first, "Add each AFFECTS row's purchase")
        _code, out, _err = inproc_let_go(root, 'find-missing-history', '--details')
        self.assertLess(out.index('left UNBOOKED'), out.index('To fix a sale with no purchase'))
        self.assertIn('no MGR row of the shares given up', out)
        for command in ('sanity', 'find-missing-history'):
            row, = json.loads(inproc_let_go(root, command, '--json')[1])['unbooked_rows']
            self.assertEqual((row['account'], row['symbols']), ('margin', ['ZXQ.TO']))
            self.assertTrue(row['row'].startswith('q.csv:3:'), row)

    def test_an_rbc_row_and_shares_bought_before_the_data(self):
        root = self._project(
            'r.csv', P.RBC_HEAD
            + P.rbc('2026-03-03', 'Buy', 'ZYQ', 'ZYQ CORP', 30, '-300', 'ZYQ CORP', '10')
            + P.rbc('2026-06-02', 'Journal Entry', 'ZXQ', 'ZXQ INC', 25, '0',
                    'QQQ - ZXQ INC UNITS OF AN UNKNOWN KIND'),
            {'ZYQ.TO': 30, 'ZXQ.TO': 25, 'ZWQ.TO': 5})
        _code, out, _err = inproc_let_go(root, 'sanity')
        self._before(out, '(ZXQ.TO)', 'bought before your data, step 5b')
        self.assertIn('  margin r.csv:3 2026-06-02', out)

    def test_nothing_said_where_no_row_names_it(self):
        root = self._project(
            'q.csv', P.QT_HEAD + P.qt('2026-03-03', 'Sell', 'ZYQ.TO', 'ZYQ CORP', -30, 300, 10,
                                      'Trades')
            + P.qt('2026-06-02', 'MGR', 'ZXQ.TO', 'ZXQ INC MERGER', 30,
                   act='Corporate actions'), {'ZYQ.TO': 10, 'ZXQ.TO': 0})
        for command in ('sanity', 'find-missing-history'):
            self.assertNotIn('left UNBOOKED: book', inproc_let_go(root, command)[1])
            self.assertEqual(json.loads(inproc_let_go(root, command, '--json')[1])
                             ['unbooked_rows'], [])


class TestTheRowsThatNameASymbol(unittest.TestCase):

    def _root(self, *lines, ticker_map=''):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'reports').mkdir()
        (root / 'reports' / 'm.sum').write_text('OK\n' + ''.join(
            f'  warning: UNBOOKED: [{KEY.format(n)}] {ln}\n' for n, ln in enumerate(lines, 2)))
        (root / 'ticker.map').write_text(ticker_map)
        return root

    def _named(self, line, symbol, **kw):
        return bool(naming(self._root(line, **kw), [('m', symbol)]))

    def test_each_brokers_words(self):
        for line, symbol, want in (
                ("2026-06-02 action 'MGR' moves 30 ZXQ.TO ('ZXQ INC'): x", 'ZXQ.TO', True),
                ("02-06-2026 DIV ZXQ (amount 8.00): x", 'ZXQ.TO', True),
                ("2026-06-02 orphan spend 0.1 ETH (Kraken ledger refid x): x", 'ETH', True),
                ("2026-06-02 Stocks row 'ZXQ(US0000000001) Tendered to US0000000002' x",
                 'ZXQ.US', True),
                ("2026-06-02 DIV ZXQ: x", 'ZXQ260717C00010000.TO', True),
                ("2026-06-02 DIV C: x", 'C.US', True),
                ("2026-06-02 DIV ZXQ carries -4.95 CAD (Commission): x", 'C.US', False),
                # Another security, a word of a Description, the words of the line.
                ("2026-06-02 DIV ZXQ: x", 'ZX.TO', False),
                ("2026-06-02 DIV ZXQ.TO: x", 'ZXQ.B.TO', False),
                ("2026-06-02 DIV ZXQ ('AMBER GOLD CORP'): x", 'GOLD.TO', False),
                ("2026-06-02 action 'MGR' moves 3 ZXQ: NOT booked.", 'MGR.US', False),
                ("2026-06-02 DIV ZXQ: x — NOT booked.", 'NOT.TO', False)):
            with self.subTest(line=line, symbol=symbol):
                self.assertEqual(self._named(line, symbol), want)

    def test_the_symbol_ticker_map_makes_of_it(self):
        line = "2026-06-02 action 'MGR' moves 30 D012345 ('ZXQ INC'): x"
        self.assertFalse(self._named(line, 'ZXQ.TO'))
        self.assertTrue(self._named(line, 'ZXQ.TO', ticker_map='GLOBAL D012345.TO ZXQ.TO\n'))

    def test_a_row_is_named_once_and_in_its_account(self):
        root = self._root("2026-06-02 DIV ZXQ: one", "2026-06-02 DIV ZXQ: two")
        (root / 'reports' / 'm.sum').write_text(
            (root / 'reports' / 'm.sum').read_text() * 2 + 'warning: UNBOOKED: ZXQ no row\n')
        self.assertEqual([r.key for r in account_rows(root, 'm')],
                         [KEY.format(2)[4:], KEY.format(3)[4:], None])
        self.assertEqual(naming(root, [('other', 'ZXQ.TO')]), [])
        self.assertEqual(documents(naming(root, [('m', 'ZXQ.TO')]))[2],
                         {'account': 'm', 'row': None, 'symbols': ['ZXQ.TO'], 'text': 'ZXQ no row'})

    def test_many_rows_are_cut_without_details(self):
        rows = naming(self._root(*[f"2026-06-02 DIV ZXQ: {'long ' * 40}"] * 7), [('m', 'ZXQ.TO')])
        lines = said(rows)
        self.assertEqual((len(lines), lines[-1]), (6, '  +3 more (--details)'))
        self.assertEqual(max(map(len, lines)), 100)
        self.assertEqual(len(said(rows, details=True)), 8)
        self.assertEqual(said([]), [])


if __name__ == '__main__':
    unittest.main()
