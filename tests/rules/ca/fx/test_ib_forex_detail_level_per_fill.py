"""IB Forex conversions at their detail level, per fill (backlog TJ-5999,
TJ-4451). A statement's Forex fill given at Trade (execution) level only
was dropped, by the parse's Cash Report tally and by the cash events alike,
when another category had Order rows: both asked one statement-wide "has
Order rows", while securities ask per fill (audit S060-10, TJ-0965). An
execution-level row is a duplicate only when an Order row covers the same
fill (category, symbol, currency, account, day), and the parse, the cash
events and the securities read that one test. Synthetic data only; account
ids are fake (pii-ok).
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.lib import cash_lines, fx_cash_v2
from taxjson.parsers.registry import parser_class
from taxjson.parsers.settings import ParseSettings
from _support.ib_statement_rows import HEAD, TRADES_H, _trade

_A = 'U1234567'
_PERIOD = 'Statement,Data,Period,"January 1, 2025 - December 31, 2025"\n'
_STOCK = _trade('SYN', '2025-01-06, 10:00:00', 10, 10, -100, -1, cur='CAD', acct=_A)


def _fx(when, qty, proceeds, disc='Trade'):
    """A USD.CAD conversion at 1.5: `qty` USD for `proceeds` CAD."""
    return _trade('USD.CAD', when, qty, 1.5, proceeds, cat='Forex', cur='CAD',
                  acct=_A, disc=disc)


def _report(usd, cad, comm=0):
    """A Cash Report whose Trades lines are `usd` and `cad` (the parse
    reconciles its rows against them) and an opening USD balance of 1000."""
    lines = [('Starting Cash', 'USD', 1000), ('Ending Cash', 'USD', 1000 + usd),
             ('Trades (Sales)', 'USD', usd), ('Trades (Sales)', 'CAD', cad)]
    if comm:
        lines.append(('Commissions', 'CAD', comm))
    return ('Cash Report,Header,Currency Summary,Currency,Total\n'
            + ''.join(f'Cash Report,Data,{a},{c},{v}\n' for a, c, v in lines))


class TestForexLevelPerFill(unittest.TestCase):

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)

    def _parsed(self, *rows, usd=None, cad=0, comm=0, header=TRADES_H):
        """The parser after its parse of the statement (its rows on
        `rows_read`, its messages on `said`): its cash events and cash
        problem. No Cash Report section when `usd` is None."""
        p = self.dir / 'ib.csv'
        p.write_text(HEAD + _PERIOD + header + ''.join(rows)
                     + ('' if usd is None else _report(usd, cad, comm)))
        parser = parser_class('ib')()
        parser.configure(ParseSettings.for_country('canada'))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            parser.rows_read = parser.parse_file(p)
        parser.said = err.getvalue()
        return parser

    @staticmethod
    def _conversions(ex):
        return [(e['date'], e['from_ccy'], e['from_amt']) for e in ex.cash_events
                if e['kind'] == 'FXCONV']

    @rule(R.CA_FX_07)
    def test_trade_level_conversions_beside_a_stocks_order_rows_reach_the_ledger(self):
        # The review's case: a round trip at Trade level, a stock at Order
        # level. Its gain on the opening USD (cost 1000 CAD, sold for 1500).
        trip = (_fx('2025-06-02, 10:00:00', -1000, 1500)
                + _fx('2025-06-03, 10:00:00', 1000, -1500))
        for name, stock, cad, comm in (('no stock', '', 0, 0),
                                       ('a stock at Order level', _STOCK, -100, -1)):
            with self.subTest(name):
                ex = self._parsed(stock, trip, usd=0, cad=cad, comm=comm)
                self.assertEqual((self._conversions(ex), ex.cash_problem),
                                 ([('2025-06-02', 'USD', 1000.0),
                                   ('2025-06-03', 'CAD', 1500.0)], ''))
                rows = [dict(r, _book='margin/ib') for r in ex.rows_read]
                events = [dict(e, label='margin', book='margin/ib', broker='ib',
                               file='ib.csv') for e in ex.cash_events]
                line = cash_lines.parse_line('CASHOPEN 2025-01-01 USD 1000 1000',
                                             'cash.tt:1')
                line.update(label='margin', book='margin/ib', file='cash.tt',
                            book_problem='')
                doc = fx_cash_v2.build(rows, dict(events=events, lines=[line], problems=[],
                                                  stablecoins_as_cash=True),
                                       'CAD', 2025, lambda c, d: 1.5, country='canada')
                self.assertEqual((doc['status'], doc['net_gain']), ('computed', 500))

    @rule(R.CA_FX_07)
    def test_one_trade_level_conversion_beside_a_stocks_order_rows_reconciles(self):
        # One conversion that nets to nothing: the parse's tally dropped it
        # too, and the Cash Report that holds it stopped the parse.
        ex = self._parsed(_STOCK, _fx('2025-06-02, 10:00:00', -1000, 1500),
                          usd=-1000, cad=1400, comm=-1)
        self.assertEqual((self._conversions(ex), ex.cash_problem),
                         ([('2025-06-02', 'USD', 1000.0)], ''))

    @rule(R.CA_FX_07)
    def test_an_order_row_still_hides_its_own_execution_rows(self):
        # June 2: the conversion's Order row and its two execution rows, one
        # conversion. June 3: another conversion at Trade level only, read.
        ex = self._parsed(_STOCK, _fx('2025-06-02, 10:00:00', -1000, 1500, 'Order'),
                          _fx('2025-06-02, 10:00:00', -600, 900),
                          _fx('2025-06-02, 10:00:00', -400, 600),
                          _fx('2025-06-03, 10:00:00', 500, -750),
                          usd=-500, cad=650, comm=-1)
        self.assertEqual((self._conversions(ex), ex.cash_problem),
                         ([('2025-06-02', 'USD', 1000.0), ('2025-06-03', 'CAD', 750.0)],
                          ''))

    @rule(R.CA_FX_07)
    def test_an_order_row_the_parse_does_not_read_is_no_event(self):
        # The Order row's row type padded (a spreadsheet's re-save): the
        # parse leaves it UNBOOKED and reads its execution row, which no
        # Order row of its own levels covers. The events read the same
        # rows: one conversion, not the Order row and its execution both.
        order = _fx('2025-06-02, 10:00:00', -1000, 1500, 'Order')
        ex = self._parsed(order.replace('Trades,Data,', 'Trades,Data ,', 1),
                          _fx('2025-06-02, 10:00:00', -1000, 1500), usd=-1000, cad=1500)
        self.assertEqual((self._conversions(ex), ex.cash_problem),
                         ([('2025-06-02', 'USD', 1000.0)], ''))

    @rule(R.CA_FX_07)
    def test_fills_under_a_header_the_parse_does_not_read_are_no_events(self):
        # A conversion's Order row and its execution row under a Trades
        # Header row whose section or row type is padded: the parse reads
        # neither (both UNBOOKED, said) and the events hold neither. Read
        # by the cash rows' own levels, both were conversions: the 1000 USD
        # converted twice.
        rows = (_fx('2025-06-02, 10:00:00', -1000, 1500, 'Order'),
                _fx('2025-06-02, 10:00:00', -1000, 1500))
        for name, header, n, unbooked in (
                ('section padded', TRADES_H.replace('Trades,', 'Trades ,', 1), 0, 2),
                ('row type padded', TRADES_H.replace(',Header,', ',Header ,', 1), 0, 2),
                ('as IB writes it', TRADES_H, 1, 0)):
            with self.subTest(name):
                ex = self._parsed(*rows, header=header)
                self.assertEqual((len(self._conversions(ex)), ex.cash_problem,
                                  ex.said.count('UNBOOKED')), (n, '', unbooked))

    @rule(R.CA_FX_07)
    def test_a_padded_asset_category_is_read_as_the_parse_reads_it(self):
        # ' Forex': the parse strips the category. At Trade level beside a
        # stock's Order rows it reconciles with the Cash Report, so it is
        # one conversion; as the Order row of a fill whose execution row is
        # written 'Forex', the Order row is the conversion.
        padded = _fx('2025-06-02, 10:00:00', -1000, 1500).replace(',Forex,', ', Forex,', 1)
        order = _fx('2025-06-02, 10:00:00', -1000, 1500, 'Order').replace(
            ',Forex,', ', Forex,', 1)
        for name, rows, cad, comm in (
                ('at Trade level beside a stock', (_STOCK, padded), 1400, -1),
                ('its Order row', (order, _fx('2025-06-02, 10:00:00', -1000, 1500)), 1500, 0)):
            with self.subTest(name):
                ex = self._parsed(*rows, usd=-1000, cad=cad, comm=comm)
                self.assertEqual((self._conversions(ex), ex.cash_problem),
                                 ([('2025-06-02', 'USD', 1000.0)], ''))


if __name__ == '__main__':
    unittest.main()
