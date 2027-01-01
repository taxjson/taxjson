"""TJ-6644: Questrade's `MGR` rows are read once (lib/questrade_exchanges):
each is a leg of an exchange the corporate-action stage books, or takes
another back, or is UNBOOKED with what is missing; never dropped by both, nor
booked by both.
"""
import random
import unittest
from collections import Counter

from tax_rules import rule
from taxjson.lib.corp_actions import (resolve_event)
from taxjson.lib.questrade_exchanges import security_name
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support.qt_mgr import buy, mgr, read


def rows_of(rng):
    """A made-up account's rows: its MGR rows (two broker accounts, exchanges
    whole, short of a leg, off their ratio, taken back, in two lots, under one
    ticker), and trades around them."""
    mgrs, other = [], []
    for n in range(rng.randint(1, 3)):
        acct = rng.choice([P.ACCT, '99900011'])
        old, new = f'ZY{"ABC"[n]}.TO', rng.choice([f'ZX{"ABC"[n]}.TO', 'ZXA.TO', f'ZY{"ABC"[n]}.TO'])
        name = f'{rng.choice(["AMBER", "BIRCH", "CEDAR"])} MINES'
        a, b = rng.choice([(1, 1), (1, 1), (1, 10), (3, 2), (1.5, 1)])
        qty = rng.choice([10, 60, 105, 200])
        got = int(qty * b / a) if rng.random() < .5 else int(qty * a / b)
        if rng.random() < .15:
            got += rng.randint(1, 40)
        day = rng.randint(1, 20)
        stated = f' @ {a}:{b}' if rng.random() < .8 else ''
        gone = [mgr(f'2026-06-{day:02d}', old, f'{name} CORP PLAN OF ARRANGEMENT{stated}', -qty,
                    acct)] * rng.choice([1, 1, 1, 2, 0])
        came = [mgr(f'2026-06-{day + rng.choice([0, 0, 0, 3, 9]):02d}', new,
                    f'{name} INC SHRS RECEIVED THRU MERGER', got or 1, acct)] * rng.choice(
                        [len(gone), len(gone), 1, 0])
        if rng.random() < .1:
            gone = [g.replace(f',{-qty},', f',{qty},') for g in gone]
        mgrs += gone + came
        if gone and rng.random() < .15:
            mgrs.append(mgr(f'2026-06-{day + 1:02d}', old,
                            f'{name} CORP PLAN OF ARRANGEMENT{stated}', qty, acct))
        if rng.random() < .8:
            other.append(buy('2026-03-02', old, qty * max(1, len(gone)), acct,
                             'Buy' if rng.random() < .9 else 'Sell'))
    return mgrs, other


class TestEachRowIsReadOnce(unittest.TestCase):

    @rule(R.CA_CORP_04)
    def test_units_booked_and_unbooked_are_the_rows(self):
        booked = refused = 0
        for seed in range(250):
            rng = random.Random(seed)
            mgrs, other = rows_of(rng)
            if not mgrs:
                continue
            want = Counter()
            for row in mgrs:
                cells = row.split(',')
                want[cells[3]] += float(cells[5])
            # (alike rows of one file are two; one in each of two files is one)
            first = {row for row in mgrs if rng.random() < .5}
            head, tail = [r for r in mgrs if r in first], [r for r in mgrs if r not in first]
            texts = [''.join(other + mgrs)]
            if seed % 3 == 1:           # each row in one of two exports
                texts = [''.join(other + head), ''.join(tail)]
            elif seed % 3 == 2:         # the second holds the first's again
                texts = [''.join(other + head), ''.join(mgrs)]
            units, events, _said = read(*texts)
            got = Counter(units)
            for ev in events:
                got[ev.source_symbol] -= ev.qty_disposed
                got[ev.target_symbol] += ev.qty_received
            booked, refused = booked + len(events), refused + bool(units)
            with self.subTest(seed=seed):
                self.assertEqual({s: q for s, q in got.items() if q},
                                 {s: q for s, q in want.items() if q})
        self.assertGreater(min(booked, refused), 60)


class TestWhatIsNoExchange(unittest.TestCase):
    """What the rows do not state is refused, with the reason."""

    OUT = mgr('2026-06-02', 'ZYA.TO', 'AMBER CORP PLAN OF ARRANGEMENT @ 1:1', -100)
    IN = mgr('2026-06-02', 'ZXA.TO', 'AMBER INC SHRS RECEIVED THRU MERGER', 100)
    BUY = buy('2026-03-02', 'ZYA.TO', 100)

    def _refused(self, why, *rows, lines=2):
        units, events, said = read(''.join(rows))
        self.assertEqual(events, [])
        self.assertEqual(said.count("action 'MGR'"), lines, said)
        self.assertIn(why, said)

    def test_a_leg_with_no_partner(self):
        why = 'no MGR row of the shares received is within 7 days'
        self._refused(why, self.BUY, self.OUT, lines=1)
        self._refused(why, self.BUY, self.OUT, self.IN.replace('2026-06-02', '2026-06-10'))
        self._refused(why, self.BUY, self.OUT, self.IN.replace(P.ACCT, '99900011'))
        self._refused('no MGR row of the shares given up', self.IN, lines=1)

    def test_quantities_off_the_ratio(self):
        self._refused('do not fit the stated ratio 1:1 either way round', self.BUY, self.OUT,
                      self.IN.replace(',100,', ',98,'))
        self._refused('its ratio is no number taxjson can read', self.BUY,
                      self.OUT.replace('@ 1:1', '@ 1;5:1').replace(
                          'AMBER CORP PLAN OF ARRANGEMENT @ 1;5:1',
                          '"AMBER CORP PLAN OF ARRANGEMENT @ 1,5:1"'), self.IN)

    def test_rows_that_name_different_securities_or_ratios(self):
        coded = self.OUT.replace('@ 1:1', '@ 1:1 FROM 00000A101 TO 00000B202')
        self._refused('name different securities', self.BUY, coded, self.IN.replace(
            'MERGER', 'MERGER FROM 00000A101 TO 00000C303'))
        self._refused('state different ratios', self.BUY, self.OUT,
                      self.IN.replace('MERGER', 'MERGER @ 1:2'))

    def test_no_ratio_and_two_days(self):
        out = self.OUT.replace(' @ 1:1', '')
        self._refused('state no ratio, and are not of one day', self.BUY, out,
                      self.IN.replace('2026-06-02', '2026-06-03'))
        _units, (event,), said = read(self.BUY + out + self.IN.replace(',100,', ',50,'))
        self.assertFalse(event.ratio_stated)
        self.assertIn('50 new for 100 old', event.summary())
        self.assertIn('50 new for 100 old', said)

    def test_cash_in_a_row(self):
        paid = mgr('2026-06-02', 'ZXA.TO', 'AMBER INC SHRS RECEIVED THRU MERGER', 100, net=50)
        self._refused('an exchange for shares and cash is not modelled', self.BUY, self.OUT, paid)
        cash = mgr('2026-06-03', 'ZYA.TO', 'AMBER CORP CASH THRU MERGER', 0, net=50)
        self._refused('an exchange for shares and cash is not modelled',
                      self.BUY, self.OUT, self.IN, cash, lines=3)

    def test_a_short_position(self):
        sold = buy('2026-03-02', 'ZYA.TO', 100, side='Sell')
        self._refused('an exchange of a short position', sold,
                      self.OUT.replace(',-100,', ',100,'), self.IN.replace(',100,', ',-100,'))
        self._refused('leave ZYA.TO short 100', sold, self.OUT, self.IN)
        self._refused('leave ZXA.TO short 40', self.BUY, self.OUT, self.IN,
                      buy('2026-05-29', 'ZXA.TO', 40, side='Sell'))

    def test_as_many_units_in_and_out_of_one_ticker(self):
        self._refused('an entry and its reversal, and the words do not say which', self.BUY,
                      self.OUT, mgr('2026-06-02', 'ZYA.TO', 'AMBER INC NEW', 100))

    def test_an_option_and_a_row_with_no_symbol(self):
        self._refused("option contract", self.BUY,
                      mgr('2026-06-02', 'ZYA', 'CALL ZYA 07/17/26 10 AMBER CORP', -1), lines=1)
        self._refused('its Symbol names no security', self.BUY,
                      mgr('2026-06-02', '', 'AMBER CORP PLAN OF ARRANGEMENT', -100), lines=1)


class TestSeveralExchanges(unittest.TestCase):

    def rows(self, *names):
        """One exchange per name in one week, each 1:1 but the last (1:10)."""
        text = ''
        for i, name in enumerate(names):
            last = i == len(names) - 1
            text += buy('2026-03-02', f'ZY{i}.TO', 100)
            text += mgr(f'2026-06-0{i + 1}', f'ZY{i}.TO', f'{name} CORP PLAN OF ARRANGEMENT @ '
                        f'{"1:10" if last else "1:1"}', -100)
        for i, name in enumerate(names):
            text += mgr(f'2026-06-0{i + 2}', f'ZX{i}.TO', f'{name} INC SHRS RECEIVED THRU MERGER',
                        10 if i == len(names) - 1 else 100)
        return text

    def test_paired_by_name_and_ratio(self):
        _units, events, _said = read(self.rows('AMBER MINES', 'BIRCH MINES', 'CEDAR POWER'))
        # (AMBER and BIRCH share a word, and a ratio)
        self.assertEqual(events, [])
        _units, events, _said = read(self.rows('AMBER GOLD', 'BIRCH MINES', 'CEDAR POWER'))
        self.assertEqual([(e.source_symbol, e.target_symbol, e.ratio_new, e.ratio_old)
                          for e in events],
                         [('ZY0.TO', 'ZX0.TO', 1, 1), ('ZY1.TO', 'ZX1.TO', 1, 1),
                          ('ZY2.TO', 'ZX2.TO', 1, 10)])

    def test_all_refused_when_the_names_do_not_tell(self):
        units, events, said = read(self.rows('AMBER GOLD', 'AMBER GOLD', 'CEDAR POWER'))
        self.assertEqual((events, len(units)), ([], 6))
        self.assertIn('3 removals and 3 receipts of shares within 7 days', said)
        self.assertIn('do not pair them one to one', said)

    @rule(R.CA_CORP_13)
    def test_two_broker_accounts_give_one_event_id(self):
        rows = [text for acct, gone, got in ((P.ACCT, 1, 1), ('99900011', 100, 80)) for text in (
            buy('2026-03-02', 'ZYA.TO', gone, acct),
            mgr('2026-06-02', 'ZYA.TO', 'AMBER CORP PLAN OF ARRANGEMENT @ 4:5', -gone, acct),
            mgr('2026-06-02', 'ZXA.TO', 'AMBER INC SHRS RECEIVED THRU MERGER', got, acct))]
        _units, events, _said = read(''.join(rows))
        # One share for one fits 4:5 both ways; the 100 for 80 settle it.
        self.assertEqual([(e.ratio_new, e.ratio_old, e.broker_account) for e in events],
                         [(4, 5, '99900011'), (4, 5, P.ACCT)])
        self.assertEqual(len({e.event_id for e in events}), 1)


class TestTheRest(unittest.TestCase):

    def test_an_exchange_taken_back(self):
        w = TestWhatIsNoExchange
        back = [r.replace('2026-06-02', '2026-06-04').replace(',-100,', ',+,').replace(
            ',100,', ',-100,').replace(',+,', ',100,') for r in (w.OUT, w.IN)]
        units, events, said = read(w.BUY + w.OUT + w.IN + ''.join(back))
        self.assertEqual((units, events), ({}, []))
        self.assertIn('4 MGR row(s) (ZYA.TO -100, ZXA.TO +100, ZYA.TO +100, ZXA.TO -100) of an '
                      'exchange that a later row takes back', said)
        # Posted again: the exchange stands.
        _units, events, _said = read(w.BUY + w.OUT + w.IN + ''.join(back)
                                     + (w.OUT + w.IN).replace('2026-06-02', '2026-06-05'))
        self.assertEqual([(e.date, e.qty_received) for e in events], [('2026-06-05', 100)])

    def test_no_look_alike_rename_is_offered_beside_it(self):
        w = TestWhatIsNoExchange
        sale = buy('2026-09-02', 'ZXA.TO', 40, side='Sell').replace('ZXA.TO CORP', 'ZYA.TO CORP')
        self.assertIn('looks renamed', read(w.BUY + sale)[2])
        self.assertNotIn('looks renamed', read(w.BUY + w.OUT + w.IN + sale)[2])

    def test_the_securitys_name(self):
        for words, name in (
                ('AMBER CORP CL A PLAN OF ARRANGEMENT @ 1:1 FROM 00A1 TO 00B2', 'AMBER CORP CL A'),
                ('AMBER INC SHRS RECEIVED THRU MERGER', 'AMBER INC'),
                ('AMBER  INC  MERGER', 'AMBER INC')):
            self.assertEqual(security_name(words), name)

    @rule(R.US_CORP_04)
    def test_a_us_project_carries_the_lots(self):
        w = TestWhatIsNoExchange
        _units, (event,), _said = read((w.BUY + w.OUT + w.IN).replace('CAD', 'USD').replace(
            '.TO', ''))
        row, = resolve_event(event, 'reorg_368', country='usa', hints={})
        self.assertEqual((row['action'], row['symbol'], row['symbol_new'], row['quantity']),
                         ('SPLIT', 'ZYA.US', 'ZXA.US', 1))


if __name__ == '__main__':
    unittest.main()
