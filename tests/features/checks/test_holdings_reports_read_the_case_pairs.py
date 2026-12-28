"""A holdings file or broker positions report spells a symbol as the
books do: a ticker.map line that says two spellings differing only in
letter case are two securities is read by `tjs sanity` and `tjs opening`
too (backlog TJ-5073, TJ-4610; CA-SL-01).

The readers upper-cased every symbol, so with `DISTINCT ZYXa.TO ZYXA.TO`
the books held ZYX.A.TO and ZYXA.TO while the holdings file's ZYXa.TO
row was compared as ZYXA.TO: `tjs sanity` listed two discrepancies that
were not there, and `tjs opening` wrote the class's shares as two
`OPENING ... ZYXA.TO` lines, so the next run booked them into ZYXA.TO's
pool: a later sale of ZYXA.TO took a third of the class's cost (cost
66.67, gain 58.33, where the books give cost 100, gain 25). Now:

(a) each reader (a [[holding]] TOML, RBC's Holdings Export, IB's Open
    Positions) books a symbol as the parsers do (lib/symbol_case
    `book_symbol`): the DISTINCT line's lower-case spelling is its class
    (ZYX.A.TO), a GLOBAL line's one security, and with no line a symbol
    in one spelling is upper-cased as before;
(b) a file that spells one symbol two ways that differ only in letter
    case, with no ticker.map line saying which they are, is refused
    (exit 2), naming each row and the two lines that answer it;
(c) the project: `tjs sanity margin=holdings.toml` finds nothing,
    `tjs opening` writes ZYX.A.TO's and ZYXA.TO's lines, and the run
    after it books the sale of ZYXA.TO at its own cost;
(d) where `tjs sanity` reads the last run's work/ticker.map.effective (a
    `.tt` RENAME), its refusal says that `tjs run` writes it: the line
    added, the refusal stands until the run;
(e) `tjs opening` refuses a ticker.map it cannot read (undecodable
    bytes), naming it, where it wrote the class under the upper-case
    symbol, nothing said; one with a line it does not know is read.

Every fixture is SYNTHETIC: invented ZY* tickers, made-up amounts and
account ids.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

from taxjson.lib import positions_reports as P
from _support.qt_gambit_transfers import _run
from _support.symbols_case_projects import case_project

CASE = {'ZYXa.TO': 'distinct'}

TOML = ('[meta]\nas_of = "2024-06-30"\n\n'
        '[[holding]]\nsymbol = "ZYXa.TO"\nquantity = 10\ncurrency = "CAD"\n'
        'total_cost = 100\n\n'
        '[[holding]]\nsymbol = "ZYXA.TO"\nquantity = 5\ncurrency = "CAD"\n'
        'total_cost = 100\n')

RBC_HOLD = (
    "Holdings Export as of Jun 30, 2024 at 9:00:28 am ET\n\n"
    '"Account","Product","Symbol","Name","Quantity","Currency",'
    '"Last Price","Total Book Cost","Total Market Value"\n'
    '"99900099","Equities","ZYXa","ZYX CLASS a","10","CAD","10.00",'
    '"100.00","100.00"\n'
    '"99900099","Equities","ZYXA","ZYXA CORP","5","CAD","20.00",'
    '"100.00","100.00"\n')

_OP_H = ("Open Positions,Header,DataDiscriminator,Asset Category,Currency,"
         "Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,"
         "Unrealized P/L,Code\n")
IB_STATEMENT = (
    "Statement,Header,Field Name,Field Value\n"
    "Statement,Data,BrokerName,Interactive Brokers Canada Inc.\n"
    "Statement,Data,Title,Activity Statement\n"
    'Statement,Data,Period,"January 1, 2024 - June 30, 2024"\n'
    "Account Information,Header,Field Name,Field Value\n"
    "Account Information,Data,Account,U1234567\n"
    + _OP_H
    + "Open Positions,Data,Summary,Stocks,CAD,ZYXa,10,1,10,100,10,"
      "100,0,\n"
    + "Open Positions,Data,Summary,Stocks,CAD,ZYXA,5,1,20,100,20,"
      "100,0,\n"
    + "Open Positions,Total,,Stocks,CAD,,,,,200,,200,0,\n")

REPORTS = (('holdings.toml', TOML), ('rbc_holdings.csv', RBC_HOLD),
           ('ib_positions.csv', IB_STATEMENT))


def _read(td, name, text, case=None):
    p = Path(td) / name
    p.write_text(text)
    return P.read_positions(p, case)


def _rows(rep):
    return sorted((r.symbol, r.quantity) for r in rep.rows)


@rule(R.CA_SL_01)
class TestReadersBookTheCasePairs(unittest.TestCase):
    """(a)"""

    def test_a_distinct_line_names_the_class(self):
        for name, text in REPORTS:
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                rep = _read(td, name, text, CASE)
                self.assertEqual(_rows(rep), [('ZYX.A.TO', 10.0),
                                              ('ZYXA.TO', 5.0)])

    def test_a_global_line_names_one_security(self):
        for name, text in REPORTS:
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                rep = _read(td, name, text, {'ZYXa.TO': 'same'})
                self.assertEqual(_rows(rep), [('ZYXA.TO', 5.0),
                                              ('ZYXA.TO', 10.0)])

    def test_one_spelling_in_lower_case_is_upper_cased(self):
        for name, text in REPORTS:
            one = '\n'.join(ln for ln in text.split('\n')
                            if 'ZYXA' not in ln or 'ZYXa' in ln)
            if name == 'holdings.toml':
                one = text.split('[[holding]]\nsymbol = "ZYXA.TO"')[0]
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                rep = _read(td, name, one)
                self.assertEqual(_rows(rep), [('ZYXA.TO', 10.0)])


@rule(R.CA_SL_01)
class TestTwoSpellingsAreRefused(unittest.TestCase):
    """(b)"""

    def test_each_reader(self):
        for name, text in REPORTS:
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                with self.assertRaises(P.PositionsSpellingError) as cm:
                    _read(td, name, text)
                said = ' '.join([str(cm.exception), *cm.exception.details])
                self.assertIn('spells ZYXA.TO 2 ways, differing only in '
                              'letter case', said)
                self.assertIn('`GLOBAL ZYXa.TO ZYXA.TO`', said)
                self.assertIn('`DISTINCT ZYXa.TO ZYXA.TO` (booked '
                              'ZYX.A.TO)', said)


# RBC trades: the class bought for 100, ZYXA for 100 (5 shares), ZYXA
# sold after the snapshot for 125.
_RBC_ROWS = (('02/01/2024', 'Buy', 'ZYXa', 'ZYX CLASS a SHARES', '10',
              '10.00', '02/02/2024', '-100.00'),
             ('02/05/2024', 'Buy', 'ZYXA', 'ZYXA CLASS A CORP', '5',
              '20.00', '02/06/2024', '-100.00'))
_RBC_SALE = ('08/01/2024', 'Sell', 'ZYXA', 'ZYXA CLASS A CORP', '5',
             '25.00', '08/02/2024', '125.00')


def _rbc(rows):
    out = ('Account Activity Detail Report\n"Account Number: 99900099"\n'
           '"Date Range: January 1, 2024 - December 31, 2024"\n\n'
           'Date,Activity,Symbol,Description,Quantity,Price,'
           'Settlement Date,Currency,Value,Amount\n')
    for day, act, sym, desc, qty, price, settle, amt in rows:
        out += (f'{day},{act},{sym},{desc} - {act},{qty},{price},{settle},'
                f'CAD,{amt},{amt}\n')
    return out


def _project(td, rows, line='DISTINCT ZYXa.TO ZYXA.TO\n'):
    return case_project(td, 'p', {'rbc.csv': _rbc(rows)}, line,
                        beside={'holdings.toml': TOML})


def _ok(r):
    if r.returncode != 0:
        raise AssertionError((r.stdout + r.stderr)[-3000:])
    return r


@rule(R.CA_SL_01)
class TestSanityAndOpening(unittest.TestCase):
    """(c)"""

    def test_sanity_finds_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, _RBC_ROWS)
            _ok(_run(root, 'run', '--no-input'))
            r = _run(root, 'sanity', 'margin=holdings.toml')
        out = ' '.join((r.stdout + r.stderr).split())
        self.assertEqual(r.returncode, 0, out[-2000:])
        self.assertNotIn('MISSING_IN_HOLDINGS', out)
        self.assertNotIn('QTY_MISMATCH', out)

    def test_sanity_refuses_two_spellings_with_no_line(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, _RBC_ROWS[1:], line='')
            _ok(_run(root, 'run', '--no-input'))
            r = _run(root, 'sanity', 'margin=holdings.toml')
        out = ' '.join((r.stdout + r.stderr).split())
        self.assertEqual(r.returncode, 2, out[-2000:])
        self.assertIn('spells ZYXA.TO 2 ways', out)

    def test_opening_then_the_sale(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, _RBC_ROWS)
            _ok(_run(root, 'run', '--no-input'))
            _ok(_run(root, 'opening', 'margin', 'holdings.toml'))
            tt = (root / 'inputs' / 'margin'
                  / 'opening_2024-06-30.tt').read_text()
            lines = sorted(ln.split()[:3] for ln in tt.splitlines()
                           if ln.startswith('OPENING'))
            self.assertEqual(lines, [['OPENING', '2024-06-30', 'ZYX.A.TO'],
                                     ['OPENING', '2024-06-30', 'ZYXA.TO']])
            (root / 'inputs' / 'margin' / 'rbc.csv').write_text(
                _rbc(_RBC_ROWS + (_RBC_SALE,)))
            _ok(_run(root, 'run', '--no-input'))
            books = json.loads((root / 'work' / 'margin_gains_wash.json')
                               .read_text())
        sale, = [t for t in books['transactions']
                 if t.get('gain') is not None]
        self.assertEqual(sale['symbol'], 'ZYXA.TO')
        self.assertAlmostEqual(sale['gain'], 25.0, places=2)
        self.assertEqual([(i['symbol'], i['qty'], round(i['total_cost'], 2))
                          for i in books['inventory_year_end']],
                         [('ZYX.A.TO', 10.0, 100.0)])


_SAN = 'margin=holdings.toml'
_TT = 'RENAME 2024-03-01 ZOLD.TO ZNEW.TO\n'
_RENAMED = (('02/01/2024', 'Buy', 'ZYXA', 'ZYXA CLASS A CORP', '15',
             '10.00', '02/02/2024', '-150.00'),
            ('02/05/2024', 'Buy', 'ZOLD', 'ZOLD CORP', '5', '20.00',
             '02/06/2024', '-100.00'))
_HELD = TOML + ('\n[[holding]]\nsymbol = "ZNEW.TO"\nquantity = 5\n'
                'currency = "CAD"\ntotal_cost = 100\n')


class TestTheRefusalsRemedy(unittest.TestCase):
    """(d)"""

    def test_with_an_effective_map(self):
        with tempfile.TemporaryDirectory() as td:
            root = case_project(td, 'p', {'rbc.csv': _rbc(_RENAMED),
                                          'changes.tt': _TT},
                                beside={'holdings.toml': _HELD})
            _ok(_run(root, 'run', '--no-input'))
            self.assertTrue((root / 'work' / 'ticker.map.effective').exists())
            r = _run(root, 'sanity', _SAN)
            out = ' '.join((r.stdout + r.stderr).split())
            self.assertEqual(r.returncode, 2, out[-2000:])
            self.assertIn('Say in ticker.map which they are, then `tjs run` '
                          '(it writes work/ticker.map.effective, read here) '
                          'and the command again.', out)
            (root / 'ticker.map').write_text('GLOBAL ZYXa.TO ZYXA.TO\n')
            self.assertEqual(_run(root, 'sanity', _SAN).returncode, 2)
            _ok(_run(root, 'run', '--no-input'))
            r = _run(root, 'sanity', _SAN)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-2000:])

    def test_with_no_effective_map(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, _RBC_ROWS[1:], line='')
            _ok(_run(root, 'run', '--no-input'))
            r = _run(root, 'sanity', _SAN)
        out = ' '.join((r.stdout + r.stderr).split())
        self.assertIn('Say in ticker.map which they are, then the command '
                      'again.', out)


class TestOpeningReadsTheMap(unittest.TestCase):
    """(e)"""

    def _opening(self, line):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, _RBC_ROWS)
            _ok(_run(root, 'run', '--no-input'))
            (root / 'ticker.map').write_bytes(line)
            r = _run(root, 'opening', 'margin', 'holdings.toml')
            tt = root / 'inputs' / 'margin' / 'opening_2024-06-30.tt'
            return r, tt.read_text() if tt.exists() else None

    def test_undecodable(self):
        r, tt = self._opening(b'DISTINCT ZYXa.TO ZYXA.TO\n\xff\xfe bad\n')
        out = ' '.join((r.stdout + r.stderr).split())
        self.assertEqual(r.returncode, 2, out[-2000:])
        self.assertIn('ticker.map cannot be read', out)
        self.assertIn('`tjs opening` spells the report\'s symbols as '
                      'ticker.map\'s GLOBAL and DISTINCT lines of two '
                      'spellings say. Fix the file, then the command again.',
                      out)
        self.assertIsNone(tt)

    def test_a_line_it_does_not_know(self):
        r, tt = self._opening(b'DISTINCT ZYXa.TO ZYXA.TO\nNOTAKEYWORD a b\n')
        _ok(r)
        self.assertIn('OPENING 2024-06-30 ZYX.A.TO', tt)


if __name__ == '__main__':
    unittest.main()
