"""A .tt conversion keeps the evidence that decides whether a trade closes."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from _support.generic_gains import _gains
from _support.ib_statement_rows import HEAD, TRADES_H, _trade, _parse_ib
from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.lib.tt_format import json_to_tt_lines, parse_tt_line, tx_to_tt_line


class TestCloseIntentRoundTrip(unittest.TestCase):
    @rule(R.CA_ACB_11, R.CA_OPT_12)
    def test_broker_close_round_trip_keeps_gain_holdings_and_manual_reporting(self):
        csv = (HEAD + TRADES_H
               + _trade('QZRX', '2025-04-01, 10:00:00', 2, 10, -20,
                        cur='CAD', acct='U1234567', code='C')
               + _trade('QZRX', '2025-05-01, 10:00:00', 2, 12, -24,
                        cur='CAD', acct='U1234567', code='O')
               + _trade('QZRX', '2025-06-02, 10:00:00', -2, 14, 28,
                        cur='CAD', acct='U1234567', code='C'))
        _, rows, _ = _parse_ib(csv)
        before = _gains(copy.deepcopy(rows), 2025)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'book.json'
            path.write_text(json.dumps({'transactions': rows}))
            for basis in ('trade', 'settle'):
                with self.subTest(basis=basis):
                    lines = list(json_to_tt_lines(path, date_basis=basis))
                    reread = [parse_tt_line(line, account_name=rows[0]['account'])
                              for line in lines]
                    after = _gains(reread, 2025)
                    self.assertEqual(after['summary'], before['summary'])
                    self.assertEqual(after['inventory'], [])
                    self.assertEqual(len(after['manual_reporting_required']),
                                     len(before['manual_reporting_required']))
                    self.assertEqual([r.get('open_close') for r in reread], ['C', 'O', 'C'])

    def test_codes_and_no_clock_source_survive_the_display_line(self):
        for code in ('C', 'O', 'C;O', 'O;C'):
            with self.subTest(code=code):
                row = dict(action='BUYSELL', date='2025-04-01', date_settle='2025-04-02',
                           time='10:00:00', symbol='SYN.US', quantity=2, price=10,
                           net_amount=-20, fee=0, currency='USD', open_close=code,
                           no_clock='file', short_marks='description')
                result = parse_tt_line(tx_to_tt_line(row))
                self.assertEqual(result.get('open_close'), code)
                self.assertEqual(result.get('no_clock'), 'file')
                self.assertEqual(result.get('short_marks'), 'description')

    def test_description_only_short_words_become_explicit_codes(self):
        for qty, words, code in ((2, 'SYN COVER SHORT.', 'C'),
                                  (-2, 'SYN SHORT.', 'O')):
            with self.subTest(code=code):
                row = dict(action='BUYSELL', date='2025-04-01', time='10:00:00',
                           symbol='SYN.US', quantity=qty, price=10, net_amount=-qty * 10,
                           fee=0, currency='USD', description=words)
                result = parse_tt_line(tx_to_tt_line(row))
                self.assertEqual(result.get('open_close'), code)

    def test_invalid_or_duplicate_evidence_is_refused_at_the_source_line(self):
        base = 'BUYSELL 2025-04-01 10:00:00 SYN.US 2 USD 10 20 0 '
        for token in ('open_close=X', 'open_close=C;C', 'no_clock=guess',
                      'short_marks=guess', 'open_close=C open_close=O'):
            with self.subTest(token=token):
                with self.assertRaisesRegex(ValueError, 'source.tt:4'):
                    parse_tt_line(base + token, source='source.tt:4')
        with self.assertRaisesRegex(ValueError, 'source.tt:4'):
            parse_tt_line('DIVIDEND 2025-04-01 10:00:00 SYN.US USD 2 2 open_close=C',
                          source='source.tt:4')
