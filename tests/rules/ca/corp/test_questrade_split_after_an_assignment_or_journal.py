"""A split scales the holding (CA-CORP-01), and Questrade states it as the
shares received on the shares held (SPLIT ON 50 SHS): the ratio is read
against the account's position on the day. The position plan counted
trades, transfers and splits but not an option assignment's or exercise's
stock leg, nor a BRW journal leg, so a holding those carried across zero
read the wrong side (backlog TJ-4546): a short 50 assigned 100 (long 50)
then split 25 on 50 booked SPLIT 0.5, not 1.5, and the same split stating
+50 on 50 was refused as a ratio of 0. Nor did it count a spin-off's
shares, a Buy or Sell under an Activity Type other than Trades, or a TF6
transfer under one other than Transfers, though the parse books each
(TJ-5900): 100 received, 40 sold, then 30 on 60 booked SPLIT 0.5. A fee
row's Quantity, the shares the fee was charged on, is no change (TJ-5767's
run, #593). All data synthetic (made-up tickers SAMPLA, SAMPLF, ZZQ, YYS).
"""
import itertools
import re
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R
from _support.qt_parse import QH, qrow, qt_parse
from _tmpfiles import private_dir


def _split(sym, td, qty, held, name=None):
    return qrow(td=td, action='DIS', sym=sym,
                desc=f'{name or sym} STK SPLIT ON {held} SHS',
                qty=qty, price='0.00', gross='0.00', comm='0.00', net='0.00',
                cur='USD', act='Dividends')


def _splits(rows):
    txs, _ = qt_parse({'99900001.csv': rows})
    return [(t['symbol'], t['quantity']) for t in txs if t['action'] == 'SPLIT']


def _r(td, action, sym, desc, qty, price='0.00', gross='0.00', net='0.00',
       cur='USD', act='Trades', acct=None):
    """One row of no commission (the reviewer's probe rows, TJ-5900), in the
    support module's broker account unless `acct` names another."""
    return qrow(td=td, action=action, sym=sym, desc=desc, qty=qty, price=price,
                gross=gross, comm='0.00', net=net, cur=cur, act=act,
                **({'acct': acct} if acct else {}))


# A spin-off leg in Questrade's words (made-up tickers and codes).
_SP = 'YYS INC SPINOFF ON 100 SHS FROM SEC# K000001 ZZQ INC REC 02/01/25 PAY 02/03/25'


_SHORT_THEN_ASSIGNED = (
    qrow(td='2025-01-10', action='Sell', sym='SAMPLA', desc='SAMPLA INC WE ACTED AS AGENT',
         qty='-50', price='10.00', gross='500.00', comm='-4.95', net='495.05', cur='USD')
    + qrow(td='2025-03-21', action='ASN', sym='SAMPLA',
           desc='SAMPLA INC ASSIGNMENT OF OPTION PUT SAMPLA 03/21/25 10',
           qty='100', price='10.00', gross='-1000.00', comm='0.00', net='-1000.00',
           cur='USD', act='Other'))


@rule(R.CA_CORP_01)
class TestASplitAfterAnAssignmentCrossedZero(unittest.TestCase):

    def test_25_on_50_held_long_is_3_for_2(self):
        self.assertEqual(
            _splits(_SHORT_THEN_ASSIGNED + _split('SAMPLA', '2025-04-01', '25', 50)),
            [('SAMPLA.US', 1.5)])

    def test_50_on_50_held_long_is_2_for_1(self):
        self.assertEqual(
            _splits(_SHORT_THEN_ASSIGNED + _split('SAMPLA', '2025-04-01', '50', 50)),
            [('SAMPLA.US', 2.0)])

    def test_a_stock_leg_under_activity_type_trades_counts_too(self):
        # Review round 1: an ASN stock leg whose Activity Type is Trades
        # was read as no event (a Trades row not a Buy or Sell): 0.5.
        rows = _SHORT_THEN_ASSIGNED.replace(',Other,', ',Trades,')
        self.assertIn(',ASN,SAMPLA,', rows)
        self.assertNotIn(',Other,', rows)
        self.assertEqual(_splits(rows + _split('SAMPLA', '2025-04-01', '25', 50)),
                         [('SAMPLA.US', 1.5)])

    def test_a_short_holding_still_reads_short(self):
        # With no assignment the 50 held are short: 25 more short on 50
        # short is 3 for 2 as well, read on the short side.
        sell = qrow(td='2025-01-10', action='Sell', sym='SAMPLA',
                    desc='SAMPLA INC WE ACTED AS AGENT', qty='-50', price='10.00',
                    gross='500.00', comm='-4.95', net='495.05', cur='USD')
        self.assertEqual(_splits(sell + _split('SAMPLA', '2025-04-01', '-25', 50)),
                         [('SAMPLA.US', 1.5)])


@rule(R.CA_CORP_01)
class TestAShortOfAnotherSizeThanTheSplitIsOn(unittest.TestCase):
    """The review of TJ-5900 (P1-1): the side is read from the exports' rows,
    and a holding they do not hold whole reads short (its purchase in no
    export: an older export missing, a .tt line, a ticker.map fold). 40 sold
    of 100 bought elsewhere, then a 1-for-2 (30 fewer on 60) booked 1.5, and
    a 3 for 2 (30 more on 60) 0.5. Where the exports' rows net a short of
    another size than the shares the split is on, the split is UNBOOKED
    naming both ratios; a short of that size is read short as before
    (`TestASplitAfterAnAssignmentCrossedZero.test_a_short_holding_still_reads_short`)."""

    _SELL_40 = _r('2025-03-03', 'Sell', 'SYQ', 'SYQ INC WE ACTED AS AGENT', '-40',
                  '10.00', '400.00', '400.00')

    def test_the_split_is_refused_naming_both_ratios(self):
        for qty, sides in (('-30', 'SPLIT 0.5 on a long holding or 1.5 on a short holding'),
                           ('30', 'SPLIT 1.5 on a long holding or 0.5 on a short holding'),
                           ('60', 'SPLIT 2 on a long holding.')):
            with self.subTest(qty=qty):
                txs, err = qt_parse({'99900001.csv': self._SELL_40
                                     + _split('SYQ', '2025-04-01', qty, 60)})
                self.assertEqual([t for t in txs if t['action'] == 'SPLIT'], [])
                [line] = [ln for ln in err.splitlines() if 'UNBOOKED' in ln]
                flat = ' '.join(line.split())
                self.assertIn("DIS SYQ.US stock split ('SYQ STK SPLIT ON 60 SHS'): whether "
                              "the holding before it is long or short is not clear: the "
                              "exports' rows before it net short 40, not the 60 shares it "
                              "is on (a purchase or sale in no export: an older export "
                              "missing, a .tt line, a ticker.map rule) — NOT booked: ", flat)
                self.assertIn(sides, flat)

    def test_a_short_of_the_size_it_is_on_is_read_short(self):
        # Within a millionth of a share: a sum of decimal fractions, which
        # floats do not hold exactly (three sales of 0.1 net short
        # 0.30000000000000004), is the 0.3 it is on: 0.15 more short, 1.5.
        self.assertNotEqual(sum([-0.1] * 3), -0.3)
        sells = ''.join(_r(f'2025-03-0{d}', 'Sell', 'SYQ', 'SYQ INC WE ACTED AS AGENT',
                           '-0.1', '10.00', '1.00', '1.00') for d in (3, 4, 5))
        self.assertEqual(_splits(sells + _split('SYQ', '2025-04-01', '-0.15', 0.3)),
                         [('SYQ.US', 1.5)])

    def test_a_short_of_another_size_by_under_one_share_is_refused(self):
        # The bound is a millionth of a share, not one: short 100.4, the
        # row on 100 (50 more short) is refused, not booked 1.5 on a guess.
        txs, err = qt_parse({'99900001.csv': _r(
            '2025-03-03', 'Sell', 'SYQ', 'SYQ INC WE ACTED AS AGENT', '-100.4', '10.00',
            '1004.00', '1004.00') + _split('SYQ', '2025-04-01', '-50', 100)})
        self.assertEqual([t for t in txs if t['action'] == 'SPLIT'], [])
        self.assertIn("the exports' rows before it net short 100.4, not the 100 shares it "
                      "is on", ' '.join(err.split()))

    def test_a_long_holding_only_partly_in_the_exports_reads_long(self):
        # The check is the short side's alone (TJ-5940): 40 bought in the
        # exports, the row on 60 (30 more) is a 3 for 2 on a long holding,
        # as it reads today.
        buy = _r('2025-03-03', 'Buy', 'SYQ', 'SYQ INC WE ACTED AS AGENT', '40', '10.00',
                 '-400.00', '-400.00')
        self.assertEqual(_splits(buy + _split('SYQ', '2025-04-01', '30', 60)),
                         [('SYQ.US', 1.5)])


@rule(R.CA_CORP_01)
class TestASplitAfterAJournalLeg(unittest.TestCase):

    @staticmethod
    def _rows(cad_leg, usd_leg):
        """Short 50 of the US-dollar line, 100 journaled in from the CAD
        line (the legs' Symbol cells as given), then 25 on 50."""
        name = 'SAMPLF US DOLLAR FUND'
        return (
            qrow(td='2025-06-10', action='Buy', sym='SAMPLF.TO',
                 desc=f'{name} WE ACTED AS AGENT', qty='100', price='13.00',
                 gross='-1300.00', comm='-4.95', net='-1304.95', cur='CAD')
            + qrow(td='2025-07-10', action='Sell', sym='SAMPLF.U.TO',
                   desc=f'{name} WE ACTED AS AGENT', qty='-50', price='10.00',
                   gross='500.00', comm='-4.95', net='495.05', cur='USD')
            + qrow(td='2025-09-02', action='BRW', sym=cad_leg,
                   desc=f'{name} JOURNAL POSITION TO USD', qty='-100', price='0.00',
                   gross='0.00', comm='0.00', net='0.00', cur='CAD', act='Other')
            + qrow(td='2025-09-02', action='BRW', sym=usd_leg,
                   desc=f'{name} JOURNAL POSITION FROM CAD BOOK VALUE: $1038.10 '
                        'CNV@ 1.3000',
                   qty='100', price='0.00', gross='0.00', comm='0.00', net='0.00',
                   cur='USD', act='Other')
            + qrow(td='2025-10-01', action='DIS', sym='SAMPLF.U.TO',
                   desc=f'{name} STK SPLIT ON 50 SHS', qty='25', price='0.00',
                   gross='0.00', comm='0.00', net='0.00', cur='USD', act='Dividends'))

    def test_the_journaled_units_count(self):
        # Short 50, then 100 journaled in: long 50; 25 on 50 is 3 for 2.
        self.assertEqual(_splits(self._rows('SAMPLF.TO', 'SAMPLF.U.TO')),
                         [('SAMPLF.U.TO', 1.5)])

    def test_legs_named_by_the_bare_symbol_count_on_the_line_they_are_booked_on(self):
        # TJ-5625 (the mutation run of questrade, #555): the website export
        # names both legs of a journal by the bare symbol, and the USD leg is
        # booked on the security's US-dollar line (`_plan_qt_journals`), not
        # on a US listing. The position plan reads the leg's planned line:
        # by the Symbol cell and the currency the 100 went to SAMPLF.US,
        # the US-dollar line stayed short 50, and the split booked 0.5 with
        # no word.
        txs, _ = qt_parse({'99900001.csv': self._rows('SAMPLF', 'SAMPLF')})
        self.assertEqual(
            [(t['symbol'], t['quantity']) for t in txs if t['action'] == 'TRANSFER'],
            [('SAMPLF.TO', -100.0), ('SAMPLF.U.TO', 100.0)])
        self.assertEqual(_splits(self._rows('SAMPLF', 'SAMPLF')), [('SAMPLF.U.TO', 1.5)])


@rule(R.CA_CORP_01)
class TestASplitAfterRowsThePlanLeftOut(unittest.TestCase):
    """TJ-5900: each row the parse books shares from moves the position the
    split is read against. 100 received, 40 sold, then 30 on 60 is a 3 for 2
    on a long holding; with the 100 left out the 40 sold read as a short,
    and the split booked 0.5 with no word."""

    _SELL_40 = ('2025-03-03', 'Sell', '-40', '2000.00', '1995.05', 'Trades')

    @staticmethod
    def _row(sym, td, action, qty, gross, net, act, desc=None):
        return qrow(td=td, action=action, sym=sym,
                    desc=desc or f'{sym} INC WE ACTED AS AGENT', qty=qty,
                    price='0.00' if gross == '0.00' else '50.00', gross=gross,
                    comm='0.00' if gross == '0.00' else '-4.95', net=net,
                    cur='USD', act=act)

    def _after(self, sym, first):
        return _splits(self._row(sym, '2025-02-03', *first)
                       + self._row(sym, *self._SELL_40)
                       + _split(sym, '2025-04-01', '30', 60))

    def test_a_spin_offs_shares_count(self):
        # The DIS leg taxjson-corp-actions books (the parser leaves it to
        # that stage), in Questrade's words: its 100 are held.
        self.assertEqual(_splits(
            _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
               '10.00', '-1000.00', '-1000.00')
            + _r('2025-02-03', 'DIS', 'YYS', _SP, '100', act='Dividends')
            + self._row('YYS', *self._SELL_40)
            + _split('YYS', '2025-04-01', '30', 60)), [('YYS.US', 1.5)])

    def test_a_buy_under_another_activity_type_counts(self):
        self.assertEqual(self._after('YYS', (
            'Buy', '100', '-5000.00', '-5004.95', 'Other')), [('YYS.US', 1.5)])

    def test_a_transfer_under_another_activity_type_counts(self):
        self.assertEqual(self._after('YYS', (
            'TF6', '100', '0.00', '0.00', 'Other',
            'YYS INC TRANSFER BOOK VALUE 5000.00')), [('YYS.US', 1.5)])

    def test_a_transfer_counts_on_the_listing_the_parse_books_it_on(self):
        # The review of TJ-5900 (P2-1): a TF6 on a CAD row under Other, in an
        # account that trades YYS in USD alone, is booked on YYS.US; the plan
        # counted it on YYS.TO, and the split read the 40 sold as a short.
        self.assertEqual(_splits(
            _r('2025-02-03', 'TF6', 'YYS', 'YYS INC TRANSFER BOOK VALUE 5000.00',
               '100', cur='CAD', act='Other')
            + _r('2025-03-03', 'Sell', 'YYS', 'YYS INC WE ACTED AS AGENT', '-40',
                 '10.00', '400.00', '400.00')
            + _split('YYS', '2025-04-01', '30', 60)), [('YYS.US', 1.5)])

    def test_a_transfer_under_an_internal_code_counts_on_its_ticker(self):
        # A transfer in under a code the account's trades resolve by name is
        # booked on the ticker: it counts there.
        self.assertEqual(_splits(
            _r('2025-01-10', 'Buy', 'YYS', 'YYS INC WE ACTED AS AGENT', '1',
               '10.00', '-10.00', '-10.00')
            + _r('2025-02-03', 'TF6', 'R000004', 'YYS INC WE ACTED AS AGENT',
                 '100', act='Transfers')
            + _r('2025-03-03', 'Sell', 'YYS', 'YYS INC WE ACTED AS AGENT', '-41',
                 '10.00', '410.00', '410.00')
            + _split('YYS', '2025-04-01', '30', 60)), [('YYS.US', 1.5)])

    def test_an_assignment_word_row_with_cash_counts_as_the_builder_books_it(self):
        # The review of TJ-5900 (P2-2): a row of no known Action whose words
        # say ASSIGNMENT, carrying cash and naming no contract, is booked by
        # the trade builder at its Quantity: short 50, then +100, is long 50,
        # and 25 on 50 a 3 for 2.
        for action in ('', 'XYZ'):
            with self.subTest(action=action):
                self.assertEqual(_splits(
                    _r('2025-01-10', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                       '-50', '10.00', '500.00', '500.00')
                    + _r('2025-03-21', action, 'ZZQ', 'ZZQ INC ASSIGNMENT', '100',
                         '10.00', '-1000.00', '-1000.00', act='Other')
                    + _split('ZZQ', '2025-04-01', '25', 50)), [('ZZQ.US', 1.5)])

    def test_one_without_cash_is_unbooked_and_counts_for_nothing(self):
        # The same words on a row of no cash: the builder books nothing (the
        # row is UNBOOKED, said once by the parse, never by the plan that
        # reads it as the builder would), and the short 50 stays short.
        txs, err = qt_parse({'99900001.csv': (
            _r('2025-01-10', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '-50',
               '10.00', '500.00', '500.00')
            + _r('2025-03-21', '', 'ZZQ', 'ZZQ INC ASSIGNMENT', '100', act='Other')
            + _split('ZZQ', '2025-04-01', '-25', 50))})
        self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                          if t['action'] == 'SPLIT'], [('ZZQ.US', 1.5)])
        self.assertEqual(err.count('UNBOOKED'), 1, err)

    def test_an_options_rows_are_no_shares(self):
        # A contract's expiry or assignment row moves contracts, not the
        # underlying's shares: 2 held, 3 calls expired, then 2 on 2 is 2 for 1.
        for action, desc in (
                ('EXP', 'CALL ZZQ 01/17/25 50.00 ZZQ INC OPTION EXPIRATION - EXPIRED'),
                ('ASN', 'CALL ZZQ 01/17/25 50.00 ZZQ INC ASSIGNMENT')):
            with self.subTest(action=action):
                self.assertEqual(_splits(
                    _r('2025-01-06', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                       '2', '10.00', '-20.00', '-20.00')
                    + _r('2025-01-17', action, 'ZZQ.OPT', desc, '-3', act='Other')
                    + _split('ZZQ', '2025-04-01', '2', 2)), [('ZZQ.US', 2.0)])

    def test_a_row_the_books_do_not_hold_does_not_count(self):
        # A DIS row of shares that is no spin-off's leg is UNBOOKED (nothing
        # books its 100): the 40 sold stay a short, and 20 more short on 40
        # is a 3 for 2.
        self.assertEqual(_splits(
            self._row('YYS', '2025-02-03', 'DIS', '100', '0.00', '0.00',
                      'Dividends', 'YYS INC SOMETHING ON 100 SHS')
            + self._row('YYS', *self._SELL_40)
            + _split('YYS', '2025-04-01', '-20', 40)), [('YYS.US', 1.5)])


@rule(R.CA_CORP_01)
class TestAChainCountsWhereTheStageBooksIt(unittest.TestCase):
    """The review of TJ-5900 and TJ-5901: a spin-off or rights chain's
    units count once, its net, on the listing the corporate-action stage
    books them on (`_plan_qt_chains`), never by a leg's description (whose
    name key is the parent's), and a chain the plan cannot place refuses a
    split it could turn. Questrade's words; made-up tickers and codes."""

    _BUY = _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
              '10.00', '-1000.00', '-1000.00')
    _SHORT = (_r('2025-03-03', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '-100',
                 '10.00', '1000.00', '1000.00')
              + _r('2025-03-04', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '-50',
                   '10.00', '500.00', '500.00')
              + _split('ZZQ', '2025-04-01', '-25', 50))

    def test_a_leg_under_a_code_or_no_symbol_is_not_the_parents(self):
        # P1-1, a regression of TJ-5900's first fix: the leg's name key is its
        # parent's, so a leg read through it counted 100 on ZZQ, and the short
        # 50 read long: SPLIT 0.5 where 1.5 is right.
        for sym in ('K000002', ''):
            with self.subTest(symbol=sym):
                self.assertEqual(_splits(
                    self._BUY + _r('2025-02-03', 'DIS', sym, _SP, '100',
                                   act='Dividends') + self._SHORT),
                    [('ZZQ.US', 1.5)])

    def test_a_chain_counts_its_net_once_on_its_symbol(self):
        # P1-2, the S073-09 shape: a placeholder with no Symbol, its release and
        # repost under the warrant's; the stage books +100 YYSW.US.
        sp = 'ON 100 SHS FROM SEC# K000001 ZZQ INC REC 02/01/25 PAY 02/03/25'
        self.assertEqual(_splits(
            self._BUY
            + _r('2025-02-03', 'DIS', '', f'WTS ZZQ INC SPINOFF {sp}', '100',
                 act='Dividends')
            + _r('2025-02-05', 'DIS', 'YYSW', 'WTS ZZQ INC SPINOFF ON 100 SHS REC '
                 '02/01/25 PAY 02/03/25 RELEASING AS RIGHTS DIST', '-100',
                 act='Dividends')
            + _r('2025-02-05', 'DIS', 'YYSW', 'ZZQ INC PENDING RTS DIST ON 100 SHS '
                 'REC 02/01/25 PAY 02/03/25', '100', act='Dividends')
            + _r('2025-03-03', 'Sell', 'YYSW', 'YYS WTS WE ACTED AS AGENT', '-40',
                 '10.00', '400.00', '400.00')
            + _split('YYSW', '2025-04-01', '30', 60, name='YYS WTS')),
            [('YYSW.US', 1.5)])

    def test_a_dotted_or_coded_child_counts_where_the_stage_books_it(self):
        for leg_sym, traded in (('.YYS', 'YYS'), ('K000002', 'K000002')):
            with self.subTest(symbol=leg_sym):
                self.assertEqual(_splits(
                    self._BUY
                    + _r('2025-02-03', 'DIS', leg_sym, _SP, '100', act='Dividends')
                    + _r('2025-03-03', 'Sell', traded, 'YYS INC WE ACTED AS AGENT',
                         '-40', '10.00', '400.00', '400.00')
                    + _split(traded, '2025-04-01', '30', 60, name='YYS INC')),
                    [(f'{traded}.US', 1.5)])

    def test_a_chain_the_plan_cannot_place_refuses_the_split_it_could_turn(self):
        # Two symbols under one chain: the stage splits or refuses it, so the
        # 40 sold may be a short or not. The split is UNBOOKED, never guessed.
        rows = (self._BUY
                + _r('2025-02-03', 'DIS', 'YYSA', _SP, '100', act='Dividends')
                + _r('2025-02-03', 'DIS', 'YYSB', _SP, '100', act='Dividends')
                + _r('2025-03-03', 'Sell', 'YYSA', 'YYSA INC WE ACTED AS AGENT',
                     '-40', '10.00', '400.00', '400.00')
                + _split('YYSA', '2025-04-01', '30', 60, name='YYSA INC'))
        txs, err = qt_parse({'99900001.csv': rows})
        self.assertEqual([t for t in txs if t['action'] == 'SPLIT'], [])
        [line] = [ln for ln in err.splitlines() if 'UNBOOKED' in ln and 'SPLIT' in ln]
        self.assertIn('depends on a spin-off or rights chain of 2025-02-03', line)
        self.assertIn('SPLIT 1.5 on a long holding or 0.5 on a short holding', line)
        # A split the chain cannot turn is booked: the parent's.
        self.assertEqual(_splits(self._BUY + rows.split('\n', 1)[1].replace(
            _split('YYSA', '2025-04-01', '30', 60, name='YYSA INC'), '')
            + _split('ZZQ', '2025-04-01', '50', 100)), [('ZZQ.US', 1.5)])

    def test_two_chains_together_could_turn_it(self):
        # The review of TJ-5900 (P1-2): two chains the plan cannot place, of
        # 100 each, read one at a time, could not turn a short 150, and the
        # split was booked on the guess; the stage books both on YYSA (50
        # long). Together they could: refused, naming both ratios. The
        # second split is on the short's own size, so only the chains decide.
        spb = _SP.replace('REC 02/01/25 PAY 02/03/25', 'REC 02/08/25 PAY 02/10/25')
        chains = ''.join(
            _r(day, 'DIS', sym, sp, qty, act='Dividends')
            for day, sp in (('2025-02-03', _SP), ('2025-02-10', spb))
            for sym, qty in (('YYSA', '100'), ('YYSB', '-100'), ('YYSB', '100')))
        sell = _r('2025-03-03', 'Sell', 'YYSA', 'YYSA INC WE ACTED AS AGENT', '-150',
                  '10.00', '1500.00', '1500.00')
        for split, sides in (
                (_split('YYSA', '2025-04-01', '25', 50, name='YYSA INC'),
                 'SPLIT 1.5 on a long holding or 0.5 on a short holding'),
                (_split('YYSA', '2025-04-01', '-75', 150, name='YYSA INC'),
                 'SPLIT 0.5 on a long holding or 1.5 on a short holding')):
            with self.subTest(split=split):
                txs, err = qt_parse({'99900001.csv': chains + sell + split})
                self.assertEqual([t for t in txs if t['action'] == 'SPLIT'], [])
                [line] = [ln for ln in err.splitlines() if 'UNBOOKED' in ln]
                self.assertIn('depends on a spin-off or rights chain of 2025-02-10', line)
                self.assertIn(sides, line)


@rule(R.CA_CORP_01)
class TestAChainsEdges(unittest.TestCase):
    """The plan's chain reading at its edges (the review of TJ-5900 asked for
    each to be held): a removal, a chain on the split's day, a child whose
    listing its parent decides, a code `tjs run` resolved, and what the
    account context reads beside a leg. Made-up tickers and codes."""

    def _plan(self, rows, state=None):
        """The account's position plan ({listing: units}) and its parse."""
        import contextlib
        import io
        import tempfile
        from pathlib import Path
        from taxjson.lib import symbol_codes as SC
        from taxjson.lib.brokerages.questrade import QuestradeBrokerage
        from _support.qt_parse import QH
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / '99900001.csv'
            p.write_text(QH + rows, encoding='utf-8')
            sp = None
            if state is not None:
                sp = Path(d) / 'codes.state'
                sp.write_text(SC.state_text('qt', state))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                ctx = QuestradeBrokerage.prepare_files([p], symbol_codes=sp)
                par = QuestradeBrokerage()
                par.account_context = ctx
                txs = par.parse_file(p)
        plan = {k[1]: round(sum(q for _d, q in v), 6) for k, v in ctx.positions.items()}
        return plan, txs, err.getvalue()

    def test_a_chain_that_removes_units_counts_for_nothing(self):
        # The stage books no removal (it says it UNBOOKED): the 50 held stay.
        plan, txs, _err = self._plan(
            _r('2025-01-10', 'Buy', 'YYS', 'YYS INC WE ACTED AS AGENT', '50',
               '10.00', '-500.00', '-500.00')
            + _r('2025-02-05', 'DIS', 'YYS', 'WTS ZZQ INC SPINOFF ON 100 SHS REC '
                 '02/01/25 PAY 02/03/25 RELEASING AS RIGHTS DIST', '-100',
                 act='Dividends')
            + _split('YYS', '2025-04-01', '25', 50))
        self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                          if t['action'] == 'SPLIT'], [('YYS.US', 1.5)])

    def test_a_chain_of_the_splits_day_is_not_before_it(self):
        # As the plan's other rows of that day (`position_on`, before): a
        # chain it cannot place, of the split's own day, turns no side.
        rows = (_r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
                   '10.00', '-1000.00', '-1000.00')
                + _r('2025-04-01', 'DIS', 'YYSA', _SP, '100', act='Dividends')
                + _r('2025-04-01', 'DIS', 'YYSB', _SP, '100', act='Dividends')
                + _r('2025-03-03', 'Sell', 'YYSA', 'YYSA INC WE ACTED AS AGENT', '-40',
                     '10.00', '400.00', '400.00')
                + _split('YYSA', '2025-04-01', '-20', 40, name='YYSA INC'))
        _plan, txs, err = self._plan(rows)
        self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                          if t['action'] == 'SPLIT'], [('YYSA.US', 1.5)])
        self.assertNotIn('depends on a spin-off', err)

    def test_a_child_whose_listing_its_parent_decides_counts_on_the_parents(self):
        # A CAD leg whose child trades on both listings, or under a venue's
        # spelling (YYS.VN): the stage books it on the parent's listing. The
        # plan read no parent, so the split was refused (the review of
        # TJ-5900, P2-1); it reads the parent as the stage does now
        # (`qt_chain_parent`): 100 received, 40 sold, then 30 on 60 is a 3
        # for 2 on the listing both book the chain on.
        from taxjson.lib.corp_actions import parse_questrade_corporate_actions
        buy = {cur: _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
                       '10.00', '-1000.00', '-1000.00', cur=cur) for cur in ('USD', 'CAD')}
        leg = _r('2025-02-03', 'DIS', 'YYS', _SP, '100', cur='CAD', act='Dividends')

        def sell(sym, qty, cur):
            cash = f'{-10 * float(qty):.2f}'
            return _r('2025-03-03', 'Sell', sym, 'YYS INC WE ACTED AS AGENT', qty,
                      '10.00', cash, cash, cur=cur)

        def split(sym, cur):
            return _r('2025-04-01', 'DIS', sym, 'YYS INC STK SPLIT ON 60 SHS', '30',
                      cur=cur, act='Dividends')
        for what, rows, listing in (
                ('a USD parent; the child bought in CAD, sold in USD',
                 buy['USD'] + leg + _r('2025-02-10', 'Buy', 'YYS.TO',
                                       'YYS INC WE ACTED AS AGENT', '1', '10.00',
                                       '-10.00', '-10.00', cur='CAD')
                 + sell('YYS', '-40', 'USD') + split('YYS', 'USD'), 'YYS.US'),
                ('a CAD parent; the child sold in CAD and in USD',
                 buy['CAD'] + leg + sell('YYS', '-40', 'CAD') + sell('YYS', '-10', 'USD')
                 + split('YYS', 'CAD'), 'YYS.TO'),
                ('a CAD parent; the child sold as YYS.VN',
                 buy['CAD'] + leg + sell('YYS.VN', '-40', 'CAD') + split('YYS.VN', 'CAD'),
                 'YYS.TO'),
                # Interlisted: the one listing held on the chain's first day
                # is the parent's, bought that day, the dates written
                # 2025-02-03T00:00:00 (the plan's leg days are ISO, the
                # stage's the cell: both compared by the day).
                ('an interlisted parent bought on the chain day, T dates',
                 re.sub(r'(\d{4}-\d\d-\d\d) 12:00:00 AM', r'\1T00:00:00',
                        buy['CAD'] + _r('2025-01-17', 'Sell', 'ZZQ',
                                        'ZZQ INC WE ACTED AS AGENT', '-100', '10.00',
                                        '1000.00', '1000.00', cur='CAD')
                        + buy['USD'].replace('2025-01-10', '2025-02-03') + leg
                        + sell('YYS', '-40', 'USD') + sell('YYS', '-10', 'CAD')
                        + split('YYS', 'USD')), 'YYS.US')):
            with self.subTest(what):
                _plan, txs, err = self._plan(rows)
                self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                                  if t['action'] == 'SPLIT'], [(listing, 1.5)])
                self.assertNotIn('depends on a spin-off', err)
                with tempfile.TemporaryDirectory() as d:
                    p = Path(d) / '99900001.csv'
                    p.write_text(QH + rows, encoding='utf-8')
                    evs = parse_questrade_corporate_actions(p, 'margin', context_files=[p])
                self.assertEqual([(e.target_symbol, e.qty_received) for e in evs],
                                 [(listing, 100.0)])

    def test_the_listing_held_on_the_chains_first_day_is_the_parents(self):
        # An interlisted parent moved from its CAD to its USD listing between
        # the chain's two legs: the stage books the chain on the listing
        # held on its first day (audits S073-05, S074-08), and the plan
        # counts it there too, so the split on that listing is booked.
        from taxjson.lib.corp_actions import parse_questrade_corporate_actions

        def trade(day, sym, qty, cur):
            cash = f'{-10 * float(qty):.2f}'
            name = 'ZZQ INC' if sym == 'ZZQ' else 'YYS INC'
            return _r(day, 'Buy' if float(qty) > 0 else 'Sell', sym,
                      f'{name} WE ACTED AS AGENT', qty, '10.00', cash, cash, cur=cur)
        rows = (trade('2025-01-10', 'ZZQ', '100', 'CAD')
                + _r('2025-02-03', 'DIS', 'YYS', _SP, '60', cur='CAD', act='Dividends')
                + trade('2025-02-05', 'ZZQ', '-100', 'CAD')
                + trade('2025-02-05', 'ZZQ', '100', 'USD')
                + _r('2025-02-10', 'DIS', 'YYS', _SP, '40', cur='CAD', act='Dividends')
                + trade('2025-03-03', 'YYS', '-40', 'CAD')
                + trade('2025-03-03', 'YYS', '-10', 'USD')
                + _r('2025-04-01', 'DIS', 'YYS', 'YYS INC STK SPLIT ON 60 SHS', '30',
                     cur='CAD', act='Dividends'))
        _plan, txs, err = self._plan(rows)
        self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                          if t['action'] == 'SPLIT'], [('YYS.TO', 1.5)])
        self.assertNotIn('UNBOOKED', err)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / '99900001.csv'
            p.write_text(QH + rows, encoding='utf-8')
            evs = parse_questrade_corporate_actions(p, 'margin', context_files=[p])
        self.assertEqual([(e.target_symbol, e.source_symbol, e.qty_received) for e in evs],
                         [('YYS.TO', 'ZZQ.TO', 100.0)])

    def test_a_code_tjs_run_resolved_counts_on_its_listing(self):
        state = {'resolved': {'K000002': {
            'symbol': 'YYS.US', 'currency': 'USD', 'how': 'transfer',
            'evidence': 'a made-up resolution'}}, 'unresolved': {}}
        plan, txs, _err = self._plan(
            _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
               '10.00', '-1000.00', '-1000.00')
            + _r('2025-02-03', 'DIS', 'K000002', _SP, '100', act='Dividends')
            + _r('2025-03-03', 'Sell', 'YYS', 'YYS INC WE ACTED AS AGENT', '-40',
                 '10.00', '400.00', '400.00')
            + _split('YYS', '2025-04-01', '30', 60), state)
        self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                          if t['action'] == 'SPLIT'], [('YYS.US', 1.5)])
        self.assertNotIn('K000002.US', plan)

    def test_an_options_rows_hold_no_listing_in_the_plan(self):
        plan, _txs, _err = self._plan(
            _r('2025-01-06', 'Sell', 'ZZQ.OPT', 'CALL ZZQ 01/17/25 50.00 ZZQ INC',
               '-1', '1.00', '100.00', '100.00')
            + _r('2025-01-17', 'EXP', 'ZZQ.OPT', 'CALL ZZQ 01/17/25 50.00 ZZQ INC '
                 'OPTION EXPIRATION - EXPIRED', '1', act='Other'))
        self.assertEqual(plan, {})

    def test_a_leg_under_trades_or_transfers_binds_no_name(self):
        # The account context took a leg under Trades or Transfers for a trade
        # of the child under its parent's company: the parent's dividends under
        # a dotted or an internal code went to the child (P1-3).
        for kind in ('Dividends', 'Trades', 'Transfers'):
            with self.subTest(kind=kind):
                _plan, txs, _err = self._plan(
                    _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                       '100', '10.00', '-1000.00', '-1000.00')
                    + _r('2025-02-03', 'DIS', 'YYS', _SP, '100', act=kind)
                    + _r('2025-03-03', 'DIV', '.ZZQ', 'ZZQ INC CASH DIV ON 100 SHS '
                         'REC 02/20/25 PAY 03/03/25', '0', net='25.00',
                         act='Dividends')
                    + _r('2025-03-10', 'DIV', 'K000001', 'ZZQ INC CASH DIV ON 100 SHS '
                         'REC 02/27/25 PAY 03/10/25', '0', net='25.00',
                         act='Dividends'))
                self.assertEqual([t['symbol'] for t in txs
                                  if t['action'] == 'DIVIDEND'], ['ZZQ.US', 'ZZQ.US'])


@rule(R.CA_CORP_01)
class TestWhenAndWhereAChainCounts(unittest.TestCase):
    """A chain's day, its broker accounts, each symbol's units and its legs'
    copies, each held by rows on which it decides a split (the review of
    TJ-5900: five changes to the chain plan that moved a split and that no
    test saw). Made-up tickers
    and codes; broker accounts the support module's and 99900099."""

    _BUY = _r('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
              '10.00', '-1000.00', '-1000.00')

    @staticmethod
    def _sell(sym, qty, td='2025-03-03', name=None):
        cash = f'{-10 * float(qty):.2f}'
        return _r(td, 'Sell', sym, f'{name or sym + " INC"} WE ACTED AS AGENT', qty,
                  '10.00', cash, cash)

    @staticmethod
    def _said(rows):
        """(the splits booked, the UNBOOKED split lines)."""
        files = rows if isinstance(rows, dict) else {'99900001.csv': rows}
        txs, err = qt_parse(files)
        return ([(t['symbol'], t['quantity']) for t in txs if t['action'] == 'SPLIT'],
                [ln for ln in err.splitlines() if 'UNBOOKED' in ln and 'stock split' in ln])

    def test_a_chain_counts_on_its_first_day(self):
        # A placeholder of no Symbol on 02-03, its release and repost under the
        # warrant's on 02-10: the stage books +100 from 02-03, so 40 sold on
        # 02-05 and 30 on 60 on 02-07 is a 3 for 2. Counted on its last day,
        # the 40 read short.
        tail = 'ON 100 SHS REC 02/01/25 PAY 02/03/25'
        self.assertEqual(self._said(
            self._BUY
            + _r('2025-02-03', 'DIS', '', 'WTS ZZQ INC SPINOFF ON 100 SHS FROM SEC# '
                 'K000001 ZZQ INC REC 02/01/25 PAY 02/03/25', '100', act='Dividends')
            + self._sell('YYSW', '-40', '2025-02-05', 'YYS WTS')
            + _split('YYSW', '2025-02-07', '30', 60, name='YYS WTS')
            + _r('2025-02-10', 'DIS', 'YYSW', f'WTS ZZQ INC SPINOFF {tail} RELEASING '
                 'AS RIGHTS DIST', '-100', act='Dividends')
            + _r('2025-02-10', 'DIS', 'YYSW', f'ZZQ INC PENDING RTS DIST {tail}', '100',
                 act='Dividends')), ([('YYSW.US', 1.5)], []))

    def test_a_chain_of_two_broker_accounts_is_placed_in_neither(self):
        # Its legs in two broker accounts: the stage's to split. Placed in
        # either, a split in the first would be booked (0.5 on its 200, 1.5 on
        # the short 60 beside it); it is refused.
        booked, said = self._said(
            self._BUY + _r('2025-02-03', 'DIS', 'YYS', _SP, '100', act='Dividends')
            + _r('2025-02-03', 'DIS', 'YYS', _SP, '100', act='Dividends', acct='99900099')
            + self._sell('YYS', '-60') + _split('YYS', '2025-04-01', '-30', 60))
        self.assertEqual(booked, [])
        [line] = said
        self.assertIn('depends on a spin-off or rights chain of 2025-02-03', line)

    def test_a_chain_in_another_broker_account_turns_no_side(self):
        # A chain the plan cannot place, all in the second broker account: the
        # first's short 40 is read short.
        self.assertEqual(self._said(
            _r('2025-02-03', 'DIS', 'YYSA', _SP, '100', act='Dividends', acct='99900099')
            + _r('2025-02-03', 'DIS', 'YYSB', _SP, '100', act='Dividends', acct='99900099')
            + self._sell('YYSA', '-40')
            + _split('YYSA', '2025-04-01', '-20', 40, name='YYSA INC')),
            ([('YYSA.US', 1.5)], []))

    def test_a_symbols_own_units_could_turn_it(self):
        # Two symbols netting nothing (+100 YYSA, -100 YYSB): the stage may
        # book +100 on YYSA, so a short 60 there could be long 40. Refused.
        booked, said = self._said(
            _r('2025-02-03', 'DIS', 'YYSA', _SP, '100', act='Dividends')
            + _r('2025-02-03', 'DIS', 'YYSB', _SP, '-100', act='Dividends')
            + self._sell('YYSA', '-60')
            + _split('YYSA', '2025-04-01', '30', 60, name='YYSA INC'))
        self.assertEqual(booked, [])
        [line] = said
        self.assertIn('depends on a spin-off or rights chain of 2025-02-03', line)

    def test_a_leg_two_exports_hold_counts_once(self):
        # The leg in two overlapping downloads is one row: 100 received, 150
        # sold, short 50, and 25 more short on 50 is a 3 for 2.
        leg = _r('2025-02-03', 'DIS', 'YYS', _SP, '100', act='Dividends')
        self.assertEqual(self._said({
            'a_99900001.csv': self._BUY + leg,
            'b_99900001.csv': leg + self._sell('YYS', '-150')
            + _split('YYS', '2025-04-01', '-25', 50)}), ([('YYS.US', 1.5)], []))


@rule(R.CA_CORP_01)
class TestThePlanReadsARowAsClassifyDoes(unittest.TestCase):
    """The position plan (`_qt_position_event`) reads a row of shares as the
    branch of the parse that books it: `_qt_route` gives classify's answer,
    in its order, over every action, Activity Type and kind of description
    the branches test, a blank Quantity and a Quantity of 10 (TJ-5900). A change to one that leaves the other is a
    split read on a holding the books do not hold."""

    _BUILDERS = {"_build_split": "split", "_build_stock_dividend": "stock_dividend",
                 "_build_dividend": "dividend", "_build_transfer": "transfer",
                 "_build_fee": "fee", "_build_cil": "cil",
                 "_build_reinvestment": "reinvestment", "_build_trade": "trade",
                 "_build_journal": "journal"}

    def test_every_shape_takes_classifys_branch(self):
        from taxjson.lib.brokerages.questrade import (
            QuestradeBrokerage, _QtRow, _qt_route, _quiet_resolver,
            build_qt_account_context)
        from taxjson.lib.brokerages.base import BrokerageParseError
        from taxjson.parsers.protocol import Outcome

        class Parser(QuestradeBrokerage):
            def _unbooked(self, row, lineno, msg, label, advice=None):
                return Outcome.reported(label)     # no export to name
        ctx = build_qt_account_context([])
        parser = Parser()
        parser.account_context = parser._ctx = ctx
        h = _quiet_resolver(ctx, QuestradeBrokerage())
        actions = ("Buy", "Sell", "buy", "TF6", "DIS", "dis", "DIV", "REI", "BRW",
                   "ASN", "EX", "EXP", "FCH", "CIL", "FXT", "XYZ")
        kinds = ("Trades", "Transfers", "Dividends", "Other", "Fees and rebates",
                 "Dividend reinvestment", "FX conversion", "Deposits", "Interest", "")
        descs = ("ZZQ INC", "ZZQ INC STK SPLIT ON 10 SHS", "ZZQ INC STOCK DIVIDEND",
                 "ZZQ INC SPINOFF FROM YYQ INC", "ZZQ JOURNAL POSITION TO USD",
                 "ZZQ JOURNALED TO USD",
                 "ZZQ CASH IN LIEU OF 0.5 SHS", "ZZQ ASSIGNMENT OF OPTION",
                 "ZZQ EXERCISE OF OPTION", "ZZQ JOURNAL ASSIGNMENT OF OPTION",
                 "CALL ZZQ 01/17/26 50 - EXPIRED",
                 "ZZQ SPINOFF ETF STK SPLIT ON 10 SHS",
                 "ZZQ SPINOFF ETF STK DIV ON 10 SHS")
        differ = []
        # A blank Quantity is 0 to both (a chain's leg of no units moves
        # nothing): the review of TJ-5901, P2-4.
        for action, kind, desc, (qty, q) in itertools.product(
                actions, kinds, descs, (("10", 10.0), ("", 0.0))):
            row = {"Transaction Date": "2025-02-03 12:00:00 AM",
                   "Settlement Date": "2025-02-03 12:00:00 AM", "Action": action,
                   "Symbol": "ZZQ", "Description": desc, "Quantity": qty,
                   "Price": "0", "Gross Amount": "0", "Commission": "0",
                   "Net Amount": "0", "Currency": "USD", "Account #": "99900099",
                   "Activity Type": kind, "Account Type": "Individual margin"}
            r = _QtRow(row, 2)
            try:
                parser.classify(r)
            except BrokerageParseError:
                continue                 # the parse refuses the row: no route
            built = self._BUILDERS.get(getattr(r.builder, "__name__", ""), "")
            if built != _qt_route(row, h, q):
                differ.append((action, kind, desc, qty, built))
        self.assertEqual(differ, [])

    def test_every_journal_leg_classify_books_the_journal_plan_reads(self):
        # TJ-5904: classify books every BRW row naming JOURNAL with units as
        # a journal leg; the journal plan read only the legs worded "JOURNAL
        # POSITION TO|FROM <CUR>", so a lone leg worded otherwise was booked
        # with no word (its units on the CAD line). One rule
        # (`qt_journal_leg`, through classify's route): each leg the parse
        # books, the plan pairs or says, booked as before; a row of either
        # wording that another branch takes (a dividend's, a conversion's, a
        # fee's, a transfer's) the plan reads not at all, and says no
        # "Booked as a transfer leg" of it (the review of TJ-5904); but a leg
        # of the known wording under Transfers, which the transfer branch
        # books as a TRANSFER, it reads and says (a code it names resolved
        # through it: the review of 2026-12-11, round 2).
        from taxjson.lib.brokerages.questrade import build_qt_account_context
        buy = _r('2025-01-06', 'Buy', 'SAMPLF', 'SAMPLF CORP WE ACTED AS AGENT', '100',
                 '10.00', '-1000.00', '-1000.00', cur='CAD')
        known = 'SAMPLF CORP JOURNAL POSITION TO USD'
        others = [(desc, act, desc == known and act == 'Transfers')
                  for desc in (known, 'SAMPLF CORP JOURNALED TO USD')
                  for act in ('Transfers', 'Dividends', 'FX conversion', 'Fees and rebates')]
        for desc, act, said in [('SAMPLF CORP JOURNALED TO USD', 'Other', True),
                                ('SAMPLF CORP JOURNAL', 'Other', True),
                                (known, 'Other', True),
                                ('SAMPLF CORP POSITION TO USD', 'Other', False)] + others:
            with self.subTest(desc=desc, act=act):
                leg = _r('2025-02-03', 'BRW', 'SAMPLF', desc, '-100', cur='CAD', act=act)
                txs, err = qt_parse({'99900001.csv': buy + leg})
                self.assertEqual([(t['symbol'], t['quantity']) for t in txs
                                  if t['action'] == 'TRANSFER'],
                                 [('SAMPLF.TO', -100.0)] if said or act == 'Transfers' else [])
                # The plan plans the rows of the known wording the parse books
                # as journal legs or as transfers (the in-leg beside it, line
                # 4, under Other and Transfers alone; one worded otherwise it
                # says, below), and no others.
                p = Path(private_dir(), '99900001.csv')
                p.write_text(QH + buy + leg + _r(
                    '2025-02-03', 'BRW', 'SAMPLF', 'SAMPLF CORP JOURNAL POSITION FROM CAD '
                    'BOOK VALUE: $1000.00 CNV@ 1.3000', '100', cur='USD', act=act),
                    encoding='utf-8')
                planned = build_qt_account_context([p]).journal_legs
                self.assertEqual(sorted(line for _f, line in planned),
                                 [3] * (said and desc == known)
                                 + [4] * (act in ('Other', 'Transfers')))
                flat = ' '.join(err.split())
                if not said:            # no journal leg (UNBOOKED, or another branch's): the plan silent
                    self.assertNotIn('a BRW journal row', flat)
                    continue
                self.assertEqual(flat.count('warning: ATTENTION:'), 1, flat)
                self.assertIn(".csv line 3: a BRW journal row", flat)
                self.assertIn("Booked as a transfer leg of SAMPLF.TO on its own", flat)
                worded = 'POSITION' in desc
                self.assertEqual("has no partner —" in flat, worded, flat)
                self.assertEqual("is not worded '<NAME> JOURNAL POSITION TO|FROM <CUR>', so it has "
                                 "no partner the parser can pair" in flat, not worded, flat)
                self.assertEqual("only if `tjs run` joins the two lines by their transfer journal"
                                 in flat, not worded, flat)
                self.assertEqual("'<NAME> JOURNAL POSITION TO USD' (-units, in CAD) and '<NAME> JOURNAL "
                                 "POSITION FROM CAD BOOK VALUE: $X CNV@ r' (+units, in USD), or the other "
                                 "way. Booked" in flat, not worded, flat)
        # A leg of no units is none (the parse books it as no leg), nor is one
        # of no Symbol, which the parse refuses naming the row: the plan
        # says neither.
        from taxjson.lib.brokerages.questrade import build_qt_account_context
        for sym, desc, qty, act in (('SAMPLF', known, '0', 'Other'),
                                    ('SAMPLF', known, '0', 'Transfers'),
                                    ('SAMPLF', 'SAMPLF CORP JOURNALED TO USD', '', 'Other'),
                                    ('', 'SAMPLF CORP JOURNALED TO USD', '-100', 'Other')):
            with self.subTest(sym=sym, desc=desc, qty=qty, act=act):
                p = Path(private_dir(), '99900001.csv')
                p.write_text(QH + buy + _r('2025-02-03', 'BRW', sym, desc, qty, cur='CAD', act=act),
                             encoding='utf-8')
                said = build_qt_account_context([p]).messages
                self.assertFalse([m for m in said if 'a BRW journal row' in m], said)
        # The rule itself: Action as the parser reads it, any case, units moved.
        from taxjson.lib.brokerages.questrade import qt_journal_leg
        row = {"Action": " brw ", "Description": "SAMPLF CORP journaled to usd"}
        for r, q, leg in ((row, -100.0, True), (row, 2e-9, True), (row, 1e-9, False),
                          (row, 0.0, False), (dict(row, Action="TF6"), 10.0, False),
                          (dict(row, Description="SAMPLF CORP TO USD"), 10.0, False)):
            with self.subTest(row=r, q=q):
                self.assertIs(qt_journal_leg(r, q), leg)


@rule(R.CA_CORP_01)
class TestAFeeRowsQuantityMovesNoPosition(unittest.TestCase):
    """A fee row may state the shares it was charged on in its Quantity
    (the parse books the fee alone: TJ-5657). Counted as shares, it made a
    short of 100 read flat, and a 3 for 2 on the short (50 more short on
    100) booked 0.5 (TJ-5767's run of questrade, #593)."""

    def test_a_short_stays_short_past_a_fee_row(self):
        rows = (qrow(td='2025-02-03', action='Sell', sym='ZZQ',
                     desc='ZZQ INC WE ACTED AS AGENT', qty='-100', price='50.00',
                     gross='5000.00', comm='-4.95', net='4995.05', cur='USD')
                + qrow(td='2025-03-03', action='FCH', sym='ZZQ',
                       desc='STOCK BORROW FEE 100 SHARES ZZQ', qty='100',
                       price='0.00', gross='0.00', comm='0.00', net='-2.50',
                       cur='USD', act='Fees and rebates')
                + _split('ZZQ', '2025-04-01', '-50', 100))
        txs, _ = qt_parse({'99900001.csv': rows})
        self.assertEqual([(t['action'], t['symbol']) for t in txs if t['action'] == 'FEE'],
                         [('FEE', 'ZZQ.US')])
        self.assertEqual(_splits(rows), [('ZZQ.US', 1.5)])


if __name__ == "__main__":
    unittest.main()
