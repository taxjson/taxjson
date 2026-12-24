"""A Questrade spin-off run end to end in a made-up Canada project: the
parser and the corporate-action stage book a chain's legs once, and the
split after it reads the holding as the books do (backlog TJ-5900,
TJ-5901), or is refused where the exports do not hold it whole. Synthetic
data only: made-up tickers and account ids."""
import json
import re
import tempfile
import unittest

from _qa_project import console, flat, tj
from _support.cli_init_projects import init_single_project
from tax_rules import rule
from taxjson.rules import ids as R


_QT_HEAD = ('Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,'
            'Gross Amount,Commission,Net Amount,Currency,Activity Type,Account #,'
            'Account Type')
_QT_SP = ('YYS INC SPINOFF ON 100 SHS FROM SEC# K000001 ZZQ INC REC 02/01/25 '
          'PAY 02/03/25')


def _qt_line(day, action, sym, desc, qty, price, net, kind='Trades'):
    return (f'{day},{day},{action},{sym},"{desc}",{qty},{price},{net},0.00,'
            f'{net},USD,{kind},99900001,Margin')


class _QtProject:
    """A made-up Canada project (`tjs init --single`, the shared builder;
    margin alone) and its run with the spin-off's election made."""

    def _export(self, d, rows):
        """The shared project at `d` (margin alone) and its export path."""
        root = init_single_project(d, keep=("margin",))
        return root, root / "inputs" / "margin" / "questrade_2025.csv", \
            _QT_HEAD + "\n" + "\n".join(rows) + "\n"

    def _run_elected(self, root):
        """(the run after the election, `tjs events margin`, `tjs list margin
        --json`'s rows by symbol: (units, cost))."""
        r = tj(root, "run", "--no-input", check=False)
        m = re.search(r"^- (\S+): \d{4}-\d\d-\d\d spinoff", console(r), re.M)
        self.assertIsNotNone(m, console(r))
        tj(root, "elections", "margin", "--set", f"{m.group(1)}=rollover_s_86_1",
           "--hint", "allocated_acb_cad=300", check=False)
        r = tj(root, "run", "--no-input", check=False)
        events = console(tj(root, "events", "margin", check=False))
        doc = json.loads(tj(root, "list", "margin", "--json", check=False).stdout)
        return r, events, {row["symbol"]: (row["qty"], round(row["cost"], 2))
                           for row in doc["rows"]}


class TestQuestradeSpinOffRunEndToEnd(_QtProject, unittest.TestCase):
    """The review of TJ-5900 and TJ-5901, run end to end in a made-up Canada
    project (`tjs init --single`, the shared builder; `tjs run`, the
    spin-off's election as s.86.1 at 300 CAD, `tjs run` again, then the
    views): the reviewer's rows."""

    @rule(R.CA_CORP_01)
    def test_a_coded_leg_leaves_the_parents_short_and_its_split(self):
        # P1-1: the leg's description named its parent, and read by it the
        # 100 counted on ZZQ: the short 50 read long, SPLIT 0.5 and -25 held.
        with tempfile.TemporaryDirectory() as d:
            root, path, text = self._export(d, [
                _qt_line('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '100', '10.00', '-1000.00'),
                _qt_line('2025-02-03', 'DIS', 'K000002', _QT_SP, '100', '0.00',
                         '0.00', 'Dividends'),
                _qt_line('2025-03-03', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '-100', '12.00', '1200.00'),
                _qt_line('2025-03-04', 'Sell', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '-50', '12.00', '600.00'),
                _qt_line('2025-04-01', 'DIS', 'ZZQ', 'ZZQ INC STK SPLIT ON 50 SHS',
                         '-25', '0.00', '0.00', 'Dividends')])
            path.write_text(text)
            r, events, held = self._run_elected(root)
        self.assertEqual(r.returncode, 0, console(r))
        self.assertRegex(flat(events), r"SPLIT 2025-04-01 \S+ ZZQ\.US ZZQ\.US 1\.5")
        self.assertEqual((held["ZZQ.US"][0], held["K000002.US"][0]), (-75, 100))

    @rule(R.CA_CORP_06)
    def test_a_legs_activity_type_leaves_the_s86_1_split_whole(self):
        # P1-3: under Trades or Transfers the leg read as a trade of the child
        # under the parent's name, and the 300 stayed in both pools.
        for kind in ('Dividends', 'Trades', 'Transfers'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                root, path, text = self._export(d, [
                    _qt_line('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                             '100', '10.00', '-1000.00'),
                    _qt_line('2025-02-03', 'DIS', 'YYS', _QT_SP, '100', '0.00',
                             '0.00', kind),
                    _qt_line('2025-03-03', 'Sell', 'YYS', 'YYS INC WE ACTED AS AGENT',
                             '-40', '10.00', '400.00'),
                    _qt_line('2025-12-30', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                             '1', '10.00', '-10.00')])
                path.write_text(text)
                r, _events, held = self._run_elected(root)
                self.assertEqual(r.returncode, 0, console(r))
                # 1010 USD at the synthetic 1.35 less the 300 moved; 60 of
                # the 100 at 3.00.
                self.assertEqual((held["ZZQ.US"], held["YYS.US"]),
                                 ((101, 1063.5), (60, 180.0)))

    def test_a_lone_leg_of_no_symbol_is_unbooked_and_strict_stops(self):
        # P1-4: booked by no one, its words were in work/*.diag alone.
        with tempfile.TemporaryDirectory() as d:
            root, path, text = self._export(d, [
                _qt_line('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '100', '10.00', '-1000.00'),
                _qt_line('2025-02-03', 'DIS', '', _QT_SP, '100', '0.00', '0.00',
                         'Dividends')])
            path.write_text(text)
            r = tj(root, "run", "--no-input", check=False)
            diag = (root / "work" / "margin_questrade_corp.json.diag").read_text()
            strict = tj(root, "run", "--no-input", "--strict", check=False)
        # The console's line is the warning's head; its whole text is the diag's.
        self.assertIn("Warning: UNBOOKED: [row=questrade_2025.csv:3:", console(r))
        self.assertIn("Questrade DIS chain of 100 units", flat(console(r)))
        self.assertIn("Questrade DIS chain of 100 units has NO resolvable target "
                      "symbol (no leg names one) — NOT booked", diag)
        self.assertNotEqual(strict.returncode, 0, console(strict))
        self.assertIn("--strict: margin: questrade corporate actions hold event(s) "
                      "taxjson could not book", flat(console(strict)))


@rule(R.CA_CORP_01)
class TestASplitOfAHoldingTheExportsDoNotHoldWhole(_QtProject, unittest.TestCase):
    """The review of TJ-5900 (P1-1), end to end: a split's side is read from
    the exports' rows, so a holding they do not hold whole read short (its
    purchase a .tt line; a chain booked by hand as its UNBOOKED line asks; a
    child under a code that a ticker.map line folds onto its ticker): 100
    held, 40 sold, then 30 on 60 booked SPLIT 0.5 and left 30 where 90 are
    held. Now the split is UNBOOKED naming both ratios, `run --strict`
    stops, and no SPLIT is booked: the person books it by hand."""

    _SPLIT_SAID = ("whether the holding before it is long or short is not clear: the "
                   "exports' rows before it net short 40, not the 60 shares it is on")
    _SIDES = "NOT booked: SPLIT 1.5 on a long holding or 0.5 on a short holding."

    def _refused(self, root, r):
        """The run `r` refused the split; `--strict` stops; no SPLIT booked."""
        diag = flat((root / "work" / "margin_questrade.json.diag").read_text())
        strict = tj(root, "run", "--no-input", "--strict", check=False)
        events = console(tj(root, "events", "margin", check=False))
        self.assertEqual(r.returncode, 0, console(r))
        self.assertRegex(console(r), r"Warning: UNBOOKED: \[row=questrade_2025\.csv:\d+:"
                                     r"[0-9a-f]{16}\] 2025-04-01 DIS \S+ stock split")
        self.assertIn(self._SPLIT_SAID, diag)
        self.assertIn(self._SIDES, diag)
        self.assertEqual(strict.returncode, 1, console(strict))
        self.assertIn("--strict: margin: questrade input has event(s) the parser could "
                      "not book", flat(console(strict)))
        self.assertNotIn("SPLIT 2025-04-01", events)

    def test_a_purchase_in_a_tt_line(self):
        with tempfile.TemporaryDirectory() as d:
            root, path, text = self._export(d, [
                _qt_line('2025-03-03', 'Sell', 'SYQ', 'SYQ CORP WE ACTED AS AGENT',
                         '-40', '10.00', '400.00'),
                _qt_line('2025-04-01', 'DIS', 'SYQ', 'SYQ CORP STK SPLIT ON 60 SHS',
                         '30', '0.00', '0.00', 'Dividends')])
            path.write_text(text)
            (path.parent / "start.tt").write_text(
                "BUYSELL 2025-01-06 10:00:00 SYQ.US 100 USD 10 -1000 0\n")
            self._refused(root, tj(root, "run", "--no-input", check=False))

    def test_a_chain_booked_by_hand_as_its_line_asks(self):
        with tempfile.TemporaryDirectory() as d:
            root, path, text = self._export(d, [
                _qt_line('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '100', '10.00', '-1000.00'),
                _qt_line('2025-02-03', 'DIS', '', 'WTS ZZQ INC SPINOFF ON 100 SHS FROM '
                         'SEC# K000001 ZZQ INC REC 02/01/25 PAY 02/03/25', '100', '0.00',
                         '0.00', 'Dividends'),
                _qt_line('2025-03-03', 'Sell', 'YYSW', 'YYS WTS WE ACTED AS AGENT',
                         '-40', '10.00', '400.00'),
                _qt_line('2025-04-01', 'DIS', 'YYSW', 'YYS WTS STK SPLIT ON 60 SHS',
                         '30', '0.00', '0.00', 'Dividends')])
            path.write_text(text)
            r = tj(root, "run", "--no-input", check=False)
            key = re.search(r"\[row=(\S+)\] 2025-02-03 Questrade DIS chain of 100 units",
                            console(r))
            self.assertIsNotNone(key, console(r))
            (path.parent / "hand.tt").write_text(
                f"BUYSELL 2025-02-03 10:00:00 YYSW.US 100 USD 0 0 0 row={key.group(1)}\n")
            r = tj(root, "run", "--no-input", check=False)
            self.assertNotIn("Questrade DIS chain of 100 units", console(r))
            self._refused(root, r)

    def test_a_code_a_ticker_map_line_folds(self):
        with tempfile.TemporaryDirectory() as d:
            root, path, text = self._export(d, [
                _qt_line('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT',
                         '100', '10.00', '-1000.00'),
                _qt_line('2025-02-03', 'DIS', 'K000002', _QT_SP, '100', '0.00', '0.00',
                         'Dividends'),
                _qt_line('2025-03-03', 'Sell', 'YYSX', 'YYSX HOLDINGS WE ACTED AS AGENT',
                         '-40', '10.00', '400.00'),
                _qt_line('2025-04-01', 'DIS', 'YYSX', 'YYSX HOLDINGS STK SPLIT ON 60 SHS',
                         '30', '0.00', '0.00', 'Dividends')])
            path.write_text(text)
            (root / "ticker.map").write_text("GLOBAL K000002.US YYSX.US\n")
            r, _events, held = self._run_elected(root)
            # The books hold the 100 received on YYSX.US, 40 sold: 60, unsplit.
            self.assertEqual(held["YYSX.US"][0], 60)
            self._refused(root, r)


if __name__ == "__main__":
    unittest.main()
