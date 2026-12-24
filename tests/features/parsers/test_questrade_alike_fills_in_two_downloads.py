"""Questrade: two alike fills of one day, one in each of two overlapping
downloads, are two rows to the account's plans (backlog TJ-5998). The
position plan (`_plan_qt_positions`, which decides a split's side) and the
look-alike rename plan (`build_qt_account_context`'s timelines) took a
row's copies across downloads by a key with no clock, settlement day,
price or gross, so two such fills were one row there while the books kept
both: with 100 + 100 bought and 150 sold, a 6-for-5 split read as 0.8 on a
short of 50. The keys take a trade's clock, settlement day, price and net
as the books hold them now (`_planned_copy`), so a CSV row and an .xlsx
copy of it, or a copy whose Settlement Date is blank beside one stating
its cycle, are still one row. Synthetic data only: made-up tickers and
accounts.
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from _support.parser_qt_rbc_rows import QH, of, q, qt_parse

from taxjson.lib.brokerages.questrade import QuestradeBrokerage

_OLD, _OTHER = 'ZZQ.TO', 'ZZR.TO'
_DAY = '2025-02-07'


def _fill(n, clock='', day=_DAY, sym=_OLD, settle=None, price='10', gross=None,
          comm='0', net=None, iso=False):
    """A Buy (n > 0) or Sell of `n` ZZQ CORP shares in CAD: its Transaction
    Date at `clock` (h:mm:ss AM, or hh:mm:ss with `iso`; the export's
    midnight when blank), its cells as an .xlsx export reaches the parser
    when `iso`."""
    gross = str(-10 * n) if gross is None else gross
    row = q(td=day, sd=settle, action='Buy' if n > 0 else 'Sell', sym=sym,
            desc='ZZQ CORP', qty=str(n), price=price, gross=gross, comm=comm,
            net=gross if net is None else net, cur='CAD')
    if clock:
        row = row.replace(f'{day} 12:00:00 AM', f'{day} {clock}', 1)
    return row.replace(' 12:00:00 AM', ' 00:00:00') if iso else row


def _split(day='2025-04-16'):
    """10 new shares 'ON 50 SHS': a 6-for-5 on a long of 50, 0.8 on a short."""
    return q(td=day, action='DIS', sym=_OLD, desc='ZZQ CORP STK SPLIT ON 50 SHS',
             qty='10', price='0', gross='0', comm='0', net='0', cur='CAD',
             act='Dividends')


def _ratios(*bodies):
    txs, err, _ = qt_parse(*bodies, taxable=True)
    return [round(t['quantity'], 9) for t in of(txs, action='SPLIT')], err


class TestAlikeFillsInTwoDownloads(unittest.TestCase):

    def test_two_fills_told_apart_by_the_clock_are_two_to_the_split(self):
        # The review's case: 10:00 in one download, 11:00 in the other.
        a = _fill(100, '10:00:00 AM')
        b = _fill(100, '11:00:00 AM') + _fill(-150, day='2025-03-12') + _split()
        for name, bodies in (('one file', (a + b,)), ('two files', (a, b))):
            with self.subTest(name):
                self.assertEqual(_ratios(*bodies)[0], [1.2])

    def test_two_fills_told_apart_by_settlement_price_or_net(self):
        # Midnight stamps both: one cell the books hold tells them apart.
        # The price alone (the commission makes the booked nets agree at
        # 1000), or the booked net alone (the Gross cells 1000 and 999.995
        # at one Net cell book nets of 1001 and 1000.995).
        sale = _fill(-150, day='2025-03-12') + _split()
        cases = {
            'settlement': (_fill(100, settle='2025-02-10'),
                           _fill(100, settle='2025-02-11')),
            'price': (_fill(100),
                      _fill(100, price='9.99', gross='-999', comm='-1', net='-1000')),
            'booked net': (_fill(100, comm='-1', net='-1001'),
                           _fill(100, gross='-999.995', comm='-1', net='-1001')),
        }
        for name, (a, b) in cases.items():
            with self.subTest(name):
                self.assertEqual(_ratios(a, b + sale)[0], [1.2])

    def test_a_copy_written_otherwise_is_one_row(self):
        # A short sale in two downloads, its copy written otherwise: one
        # sale to the books (one id), so the account is long 50 at the
        # split; counted twice it read short 50 and the split 0.8. Its
        # copy in an .xlsx download (10:00:00 for 10:00:00 AM, 00:00:00 for
        # the settlement's 12:00:00 AM, 10.00); or one whose Gross Amount
        # and Commission differ but book the same net (999.99 - 0.99 and
        # 1000 - 1 at a Net Amount of 999).
        cases = {
            'its .xlsx copy': (_fill(-100, '10:00:00 AM'),
                               _fill(-100, '10:00:00', iso=True, price='10.00',
                                     gross='1000.00')),
            'another Gross and Commission': (_fill(-100, comm='-1', net='999'),
                                             _fill(-100, gross='999.99', comm='-0.99',
                                                   net='999')),
        }
        for name, (a, b) in cases.items():
            with self.subTest(name):
                self.assertEqual(
                    _ratios(a, b + _fill(150, day='2025-03-12') + _split())[0], [1.2])

    def test_a_blank_settlement_date_is_the_cycle_the_books_hold(self):
        # One sale in two downloads, its Settlement Date blank in one and
        # its T+1 cycle on the TSX (Friday to Monday) in the other: the
        # books hold one sale (one id), long 50 at the split. Keyed by the
        # cell as written, the plan held two (short 50) and read 0.8. A
        # transfer books no settlement day of its cell (its day is the
        # Transaction Date's): one transfer out of 100 after 150 bought,
        # whatever the cells hold.
        tf6 = dict(action='TF6', sym=_OLD, desc='ZZQ CORP TRANSFER BOOK VALUE 500',
                   qty='-100', price='0', gross='0', comm='0', net='0', cur='CAD',
                   act='Transfers')
        cases = {
            'a sale': (_fill(-100, settle=''),
                       _fill(-100, settle='2025-02-10') + _fill(150, day='2025-03-12')),
            'blank in both': (_fill(-100, settle=''),
                              _fill(-100, settle='') + _fill(150, day='2025-03-12')),
            'a transfer out': (_fill(150, day='2025-01-06') + q(td=_DAY, sd='', **tf6),
                               q(td=_DAY, sd='2025-02-11', **tf6)),
        }
        for name, (a, b) in cases.items():
            with self.subTest(name):
                self.assertEqual(_ratios(a, b + _split())[0], [1.2])

    def test_the_rename_hint_reads_a_blank_settlement_date_as_its_cycle(self):
        # ZZR.TO (same description) stops with 100 open; ZZQ.TO's sale is in
        # both downloads, its Settlement Date blank in one and its cycle in
        # the other: one sale, ZZQ.TO flat, no "looks renamed".
        a = (_fill(100, sym=_OTHER, day='2025-01-06') + _fill(100)
             + _fill(-100, day='2025-03-12', settle=''))
        b = _fill(-100, day='2025-03-12', settle='2025-03-13')
        self.assertNotIn('looks renamed', _ratios(a, b)[1])
        self.assertEqual(self._timeline(a, b), [(_DAY, 100.0), ('2025-03-12', -100.0)])

    @staticmethod
    def _timeline(a, b):
        """ZZQ.TO's timeline in the rename hint's plan of downloads a, b."""
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d) / 'questrade_a.csv', Path(d) / 'questrade_b.csv']
            for p, body in zip(paths, (a, b)):
                p.write_text(QH + body, encoding='utf-8')
            with contextlib.redirect_stderr(io.StringIO()):
                ctx = QuestradeBrokerage.prepare_files(paths)
        return ctx.timelines[_OLD]

    def test_the_rename_hint_counts_both_fills(self):
        # ZZR.TO (same description) stops with 100 open; ZZQ.TO's two buys
        # read as one made its sale of 200 a short of 100 and a false
        # "looks renamed" ATTENTION.
        a = _fill(100, sym=_OTHER, day='2025-01-06') + _fill(100, '10:00:00 AM')
        b = _fill(100, '11:00:00 AM') + _fill(-200, day='2025-03-12')
        self.assertNotIn('looks renamed', _ratios(a, b)[1])
        self.assertEqual(self._timeline(a, b), [(_DAY, 100.0), (_DAY, 100.0),
                                                ('2025-03-12', -200.0)])


if __name__ == '__main__':
    unittest.main()
