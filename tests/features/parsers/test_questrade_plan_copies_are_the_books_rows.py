"""Questrade: a trade's copies in two overlapping downloads are one row to
the account's plans exactly when they are one row to the books (backlog
TJ-6097). The position plan (`_plan_qt_positions`, which decides a split's
side) and the look-alike rename plan (`build_qt_account_context`'s
timelines) keyed a trade's copies by its Symbol cell as written and its
Description with the spaces squashed, where the book keys a row by the
listing it is booked on and its words as written: a sale of 100 spelled
`ZZQ` in one download and `ZZQ.TO` in the other was two sales to the plan
and one to the books, two buys described `ZZQ CORP` and `ZZQ  CORP` one to
the plan and two to the books; a 6-for-5 split read 0.8 on a short of 50
either way, 40 shares where 60 (cost 500.00 both). The plans key a trade by
the id of the row it books now (`_planned_copy`), counted per download as
the book counts it. Synthetic data only: made-up tickers and accounts.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from _support.cli_inproc import inproc
from _support.parser_qt_rbc_rows import QH, of, q, qt_parse
from _support.suite_projects import accounts_files_project

from taxjson.lib.brokerages.questrade import QuestradeBrokerage

_OLD, _OTHER = 'ZZQ.TO', 'ZZR.TO'
_DAY = '2025-02-07'


def _fill(n, day=_DAY, sym=_OLD, desc='ZZQ CORP', clock='10:00:00 AM'):
    """A Buy (n > 0) or Sell of `n` shares at 10 CAD, at `clock`."""
    row = q(td=day, action='Buy' if n > 0 else 'Sell', sym=sym, desc=desc,
            qty=str(n), price='10', gross=str(-10 * n), comm='0', net=str(-10 * n),
            cur='CAD')
    return row.replace(f'{day} 12:00:00 AM', f'{day} {clock}', 1)


# 10 new shares 'ON 50 SHS': a 6-for-5 on a long of 50, 0.8 on a short.
SPLIT = q(td='2025-04-16', action='DIS', sym=_OLD, desc='ZZQ CORP STK SPLIT ON 50 SHS',
          qty='10', price='0', gross='0', comm='0', net='0', cur='CAD', act='Dividends')

# (download a, download b): long 50 at the split in the books.
CASES = {
    # One sale of 100 in both downloads, spelled two ways (CAD: one listing).
    'a copy spelled with another listing': (
        _fill(-100), _fill(-100, sym='ZZQ') + _fill(150, day='2025-01-06')),
    # Two buys of 100 whose words differ by a space: two rows to the book.
    'two rows whose words differ by a space': (
        _fill(100), _fill(100, desc='ZZQ  CORP') + _fill(-150, day='2025-03-12')),
    # One buy twice in one download (two fills) and once in the other: the
    # book keeps the larger count of one download, two.
    'two alike fills in one download': (
        _fill(100) * 2, _fill(100) + _fill(-150, day='2025-03-12')),
}


def _ratios(*bodies):
    txs, err, _ = qt_parse(*bodies, taxable=True)
    return [round(t['quantity'], 9) for t in of(txs, action='SPLIT')], err


def _timeline(*bodies):
    """ZZQ.TO's timeline in the rename hint's plan of the downloads."""
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for i, body in enumerate(bodies):
            paths.append(Path(d) / f'questrade_{i}.csv')
            paths[-1].write_text(QH + body, encoding='utf-8')
        with contextlib.redirect_stderr(io.StringIO()):
            ctx = QuestradeBrokerage.prepare_files(paths)
    return ctx.timelines[_OLD]


class TestThePlanCountsTheBooksRows(unittest.TestCase):

    def test_the_split_reads_the_side_the_books_hold(self):
        for name, (a, b) in CASES.items():
            with self.subTest(name):
                self.assertEqual(_ratios(a, b + SPLIT)[0], [1.2])

    def test_the_rename_hint_counts_the_books_rows(self):
        # ZZR.TO (same words) stops with 100 open beside each.
        other = _fill(100, sym=_OTHER, day='2025-01-06')
        a, b = CASES['a copy spelled with another listing']
        self.assertNotIn('looks renamed', _ratios(other + a, b)[1])
        self.assertEqual(_timeline(other + a, b),
                         [('2025-01-06', 150.0), (_DAY, -100.0)])
        a, b = CASES['two rows whose words differ by a space']
        self.assertEqual(_timeline(other + a, b),
                         [(_DAY, 100.0), (_DAY, 100.0), ('2025-03-12', -150.0)])


class TestTheRunsBooks(unittest.TestCase):
    """The books `tjs run` builds: 60 shares at a cost of 500.00."""

    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_sixty_shares(self):
        for i, name in enumerate(('a copy spelled with another listing',
                                  'two rows whose words differ by a space')):
            with self.subTest(name):
                a, b = CASES[name]
                root = accounts_files_project(
                    self.tmp / str(i), files={'margin/questrade_a.csv': QH + a,
                                              'margin/questrade_b.csv': QH + b + SPLIT})
                code, out, err = inproc(root, 'run', '--no-input')
                self.assertEqual(code, 0, out[-1000:] + err[-1000:])
                work = root / 'work'
                rows = json.loads((work / 'margin_base.json').read_text())['transactions']
                self.assertEqual(sum(r['quantity'] for r in rows if r['action'] == 'BUYSELL'),
                                 50)
                self.assertEqual([r['quantity'] for r in rows if r['action'] == 'SPLIT'], [1.2])
                book = json.loads((work / 'margin_gains_wash.json').read_text())
                self.assertEqual([(t['symbol'], t['qty'], t['total_cost'])
                                  for t in book['inventory']], [(_OLD, 60, 500)])


if __name__ == '__main__':
    unittest.main()
