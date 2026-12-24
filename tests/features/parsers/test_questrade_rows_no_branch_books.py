"""Questrade rows no branch of the parser books (backlog TJ-5614).

A row of an action the parser does not know that carries cash and no
quantity (income, a return of capital, merger cash) was a plain skip: noted
in work/*.diag and the account's .sum alone, so the console said nothing and
`tjs run --strict` passed. It is UNBOOKED now, as a row of an unknown action
that moves shares already was, and as RBC, the generic importer and Coinbase
answer a row that moves cash: any money cell (Net Amount, Gross Amount,
Commission) counts. The cash moves that are no tax event (a deposit, a
withdrawal, a contribution, a cash transfer) stay quiet
non-events, so a normal export neither warns nor fails `--strict`.

Two sibling paths answer the same way: a row an assignment or exercise word
sends to the trade builder that is no option leg and has no Gross or Net
Amount (it could move shares and say nothing), and a cash-in-lieu row whose
fraction or Net Amount reads 0 (a cash in lieu of "0" shares dropped its
cash). A row that moves nothing at all stays a skip.

All data synthetic: account 99900099, made-up tickers SAMPLQ, SAMPLZ, SAMPLX.
"""
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

import _hermetic  # (a synthetic HOME, offline: tests/_hermetic)
import _paths
from taxjson.lib.brokerages.questrade import QuestradeBrokerage
from taxjson.lib.dispatch import python_module_argv
from _support.qt_parse import QH, qrow

_ACCT = "99900099"
_BUY = qrow(td="2025-01-15", action="Buy", sym="SAMPLX.TO", desc="SAMPLX CORP WE ACTED AS AGENT",
            qty="100", price="10.00", gross="-1000.00", comm="-9.95", net="-1009.95",
            acct=_ACCT, act="Trades", atype="Individual")
_SELL = qrow(td="2025-06-20", action="Sell", sym="SAMPLX.TO", desc="SAMPLX CORP WE ACTED AS AGENT",
             qty="-100", price="15.00", gross="1500.00", comm="-9.95", net="1490.05",
             acct=_ACCT, act="Trades", atype="Individual")


def _row(action, sym="", desc="SOMETHING NEW", qty="0", gross="0.00", comm="0.00",
         net="0.00", act="Other", td="2025-04-01", cur="CAD"):
    return qrow(td=td, action=action, sym=sym, desc=desc, qty=qty, price="0.00",
                gross=gross, comm=comm, net=net, cur=cur, acct=_ACCT, act=act,
                atype="Individual")


def _parse(*rows):
    """(skip classes, rows booked, stderr) of one export holding `rows`."""
    parser = QuestradeBrokerage()
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "export.csv"
        f.write_text(QH + "".join(rows), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            txs = parser.parse_file(f)
    return parser.skip_classes(), txs, err.getvalue()


def _unbooked(err):
    return [ln for ln in err.splitlines() if ln.startswith("warning: UNBOOKED:")]


class TestUnknownActionCash(unittest.TestCase):
    """A row of an action the parser does not know: its money is enough."""

    def test_cash_and_no_quantity(self):
        (_known, reported, rest), txs, err = _parse(
            _BUY, _row("ZZQ", desc="SAMPLX CORP CASH PAYMENT", net="125.00"))
        self.assertEqual((reported, rest), ({"action ZZQ": 1}, {}))
        self.assertEqual(len(txs), 1)
        # Named by the row's key first (TJ-5652: tests/features/parsers/
        # test_unbooked_row_keys_booked_by_hand).
        [line] = _unbooked(err)
        self.assertRegex(line, r"^warning: UNBOOKED: \[row=export\.csv:3:[0-9a-f]{16}\] ")
        # Its date and facts first, then why; what to do once per file
        # (TJ-5663).
        self.assertEqual(line.split("] ", 1)[1],
            "2025-04-01 action 'ZZQ' carries 125.00 CAD (Net Amount) "
            "and no quantity ('SAMPLX CORP CASH PAYMENT'): not an action the parser knows — NOT "
            "booked.")
        self.assertEqual(len([ln for ln in err.splitlines()
                              if ln.startswith("note: book by hand (export.csv): ")]), 1)

    def test_with_a_symbol(self):
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("ZZM", sym="SAMPLQ", desc="SAMPLQ CORP MERGER CASH", net="125.00",
                       act="Corporate actions"))
        self.assertEqual((reported, rest), ({"action ZZM": 1}, {}))
        self.assertIn("action 'ZZM' for SAMPLQ carries 125.00 CAD (Net Amount) and no quantity",
                      err)

    def test_money_in_another_cell(self):
        # Any money cell: the commission alone, a gross with a zero net.
        for cells in ({"comm": "-2.50"}, {"gross": "40.00"}):
            with self.subTest(cells=cells):
                (_known, reported, rest), _txs, err = _parse(_BUY, _row("ZZQ", **cells))
                self.assertEqual((reported, rest), ({"action ZZQ": 1}, {}))
                self.assertEqual(len(_unbooked(err)), 1)

    def test_a_money_cell_that_is_no_number(self):
        # Never read as 0 (RBC, the generic importer and Coinbase count it).
        (_known, reported, rest), _txs, err = _parse(_BUY, _row("ZZQ", net="n/a"))
        self.assertEqual((reported, rest), ({"action ZZQ": 1}, {}))
        self.assertIn("action 'ZZQ' has Net Amount 'n/a' (not a number) and no quantity", err)

    def test_a_known_code_in_a_shape_no_branch_books(self):
        # Interest naming a security: no longer dropped without a word.
        (_known, reported, rest), txs, err = _parse(
            _BUY, _row("INT", sym="SAMPLQ", desc="SAMPLQ BOND INTEREST", net="8.40",
                       act="Interest"))
        self.assertEqual((reported, rest), ({"action INT": 1}, {}))
        self.assertIn(": not a shape of INT the parser books — NOT booked.", err)
        self.assertEqual([t["action"] for t in txs], ["BUYSELL"])

    def test_stock_lending_income_naming_a_security(self):
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("LFJ", sym="SAMPLX.TO", desc="STOCK LENDING INCOME", net="0.85"))
        self.assertEqual((reported, rest), ({"stock-lending income (LFJ)": 1}, {}))
        self.assertIn("stock-lending income 0.85 CAD", err)

    def test_nothing_moved_stays_a_skip(self):
        (_known, reported, rest), _txs, err = _parse(_BUY, _row("ZZQ"))
        self.assertEqual((reported, rest), ({}, {"action ZZQ": 1}))
        self.assertEqual(_unbooked(err), [])


class TestCashMovesStayQuiet(unittest.TestCase):
    """The cash moves that are no tax event: recognized non-events, never
    UNBOOKED (a normal export passes `run --strict`)."""

    def test_deposits_withdrawals_contributions_and_transfers(self):
        rows = [_BUY,
                _row("DEP", desc="DEPOSIT", net="500.00", act="Deposits"),
                _row("CON", desc="CONTRIBUTION", net="1000.00", act="Deposits"),
                _row("EFT", desc="EFT DEPOSIT", net="250.00", act="Deposits"),
                _row("WDR", desc="WITHDRAWAL", net="-300.00", act="Withdrawals"),
                _row("EWD", desc="EFT WITHDRAWAL", net="-50.00", act="Withdrawals"),
                _row("CTR", desc="CASH TRANSFER", net="75.00", act="Other"),
                # an unknown code under a cash-move type, and a cash journal
                _row("ZZD", desc="DEPOSIT", net="20.00", act="Contributions"),
                _row("TF6", desc="CASH TRANSFER IN", net="250.00", act="Transfers")]
        (known, reported, rest), _txs, err = _parse(*rows)
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual(sum(known.values()), 8)
        self.assertNotIn("UNBOOKED", err)


class TestAssignmentWordWithNoOption(unittest.TestCase):
    """A row an ASSIGNMENT / EXERCISE word sends to the trade builder that is
    no option leg and has no Gross or Net Amount ('zero-cash, not an option
    leg')."""

    LABEL = "action ZZX (zero-cash, not an option leg)"

    def test_moving_shares(self):
        (_known, reported, rest), txs, err = _parse(
            _BUY, _row("ZZX", sym="SAMPLZ", desc="SAMPLZ CORP WTS EXERCISE", qty="-10"))
        self.assertEqual((reported, rest), ({self.LABEL: 1}, {}))
        self.assertEqual(len(txs), 1)
        self.assertIn("action 'ZZX' moves -10 SAMPLZ ('SAMPLZ CORP WTS EXERCISE')", err)

    def test_a_commission_alone(self):
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("ZZX", sym="SAMPLZ", desc="SAMPLZ CORP WTS EXERCISE", comm="-1.50"))
        self.assertEqual((reported, rest), ({self.LABEL: 1}, {}))
        self.assertIn("carries -1.50 CAD (Commission) and no quantity", err)

    def test_nothing_moved_stays_a_skip(self):
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("ZZX", sym="SAMPLZ", desc="SAMPLZ CORP WTS EXERCISE"))
        self.assertEqual((reported, rest), ({}, {self.LABEL: 1}))
        self.assertNotIn("UNBOOKED", err)


class TestCashInLieuItCannotBook(unittest.TestCase):
    """A CIL row whose fraction or Net Amount reads 0."""

    def test_cash_for_a_fraction_of_0(self):
        (_known, reported, rest), txs, err = _parse(
            _BUY, _row("CIL", sym="SAMPLX.TO", desc="SAMPLX CORP CASH IN LIEU OF 0 SHS",
                       net="3.60"))
        self.assertEqual((reported, rest), ({"CIL row with no fraction/cash": 1}, {}))
        self.assertEqual(len(txs), 1)
        self.assertIn("action 'CIL' for SAMPLX.TO carries 3.60 CAD (Net Amount) and no quantity",
                      err)

    def test_cash_and_no_fraction_in_the_description(self):
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("CIL", sym="SAMPLX.TO", desc="SAMPLX CORP CASH IN LIEU OF SHARES",
                       net="1.00"))
        self.assertEqual((reported, rest), ({"action CIL": 1}, {}))
        self.assertIn(": not a shape of CIL the parser books — NOT booked.", err)

    def test_a_fraction_and_no_money_stays_a_skip(self):
        # Booked, it would be the fraction bought at $0 and sold for $0.
        (_known, reported, rest), _txs, err = _parse(
            _BUY, _row("CIL", sym="SAMPLX.TO", desc="SAMPLX CORP CASH IN LIEU OF .40000"))
        self.assertEqual((reported, rest), ({}, {"CIL row with no fraction/cash": 1}))
        self.assertNotIn("UNBOOKED", err)


class TestRunStrict(unittest.TestCase):
    """`tjs run` shows the row on the console and `run --strict` refuses it;
    the cash moves of a normal export pass `--strict`."""

    CONFIG = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\n\n[accounts.margin]\ntype = "taxable"\n')
    QUIET = [_BUY, _SELL,
             _row("DEP", desc="DEPOSIT", net="2000.00", act="Deposits", td="2025-01-10"),
             _row("WDR", desc="WITHDRAWAL", net="-400.00", act="Withdrawals", td="2025-07-02")]

    def _run(self, td, rows, *args):
        root = Path(td)
        (root / "taxjson.toml").write_text(self.CONFIG, encoding="utf-8")
        folder = root / "inputs" / "margin"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "questrade_2025.csv").write_text(QH + "".join(rows), encoding="utf-8")
        env = _hermetic.environ(TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0", NO_COLOR="1",
                                PYTHONPATH=str(_paths.REPO / "src"))
        return subprocess.run(
            python_module_argv("taxjson.bin.taxjson_run", ["-C", str(root), "run", "--no-input",
                                                           *args]),
            cwd=_paths.REPO, capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL, check=False)

    def test_unknown_action_cash_fails_strict(self):
        rows = self.QUIET + [_row("ZZQ", desc="SAMPLX CORP CASH PAYMENT", net="125.00",
                                  td="2025-05-01")]
        with tempfile.TemporaryDirectory() as td:
            r = self._run(td, rows)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("UNBOOKED", r.stdout + r.stderr)
            self.assertIn("action 'ZZQ' carries 125.00 CAD", r.stdout + r.stderr)
            rs = self._run(td, rows, "--strict")
        self.assertNotEqual(rs.returncode, 0)
        self.assertIn("--strict", rs.stderr)

    def test_cash_moves_pass_strict(self):
        with tempfile.TemporaryDirectory() as td:
            r = self._run(td, self.QUIET, "--strict")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("UNBOOKED", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
