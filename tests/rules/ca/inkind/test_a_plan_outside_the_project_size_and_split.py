"""What a plan outside the project holds for the loss rule (CA-INKIND-04, -05):
a contributed contract at the size its transfer states (backlog TJ-6497), and
contributed shares in the units a split since left them in, so that a withdrawal
of all of them leaves none (backlog TJ-6498). Each fault denied for good a loss
that is allowed.

Made-up tickers and account ids; 20 shares, amounts under 1,000."""
import json
import tempfile
import unittest
from pathlib import Path

from _support.ca_loss_runs import denied, run_books, trade
from _support.transfer_registered import _QH, _project, _run, _totals
from taxjson.lib import in_kind as ik
from taxjson.rules import ids as R
from tax_rules import rule
from tax_rules.dual import tx

Z = "ZYQ.TO"
CALL = "ZYQ251219C00010000.TO"


def _leg(day, qty, symbol, **fields):
    return ik.Leg("margin", "generic", {
        "action": "TRANSFER", "symbol": symbol, "quantity": qty, "date": day, **fields}, symbol)


def _move(kind, day, qty, symbol=Z, plan_leg=None, **fields):
    return ik.Move(kind, _leg(day, -qty if kind == ik.CONTRIBUTION else qty, symbol, **fields),
                   plan_leg, "tfsa", qty, day, fmv=100.0, currency="CAD")


def _split(day, ratio, symbol=Z, new=""):
    return {"action": "SPLIT", "date": day, "symbol": symbol, "symbol_new": new, "quantity": ratio,
            "account": "margin", "time": "09:00:00"}


def _marked(moves, rows=(), taxable=()):
    rows = [dict(r) for r in rows]
    ik.mark_sheltered(rows, moves, currency="CAD", taxable=taxable)
    return [r for r in rows if r["action"] != "SPLIT"]


def _units(moves, **kw):
    return [r["quantity"] for r in _marked(moves, **kw)]


class TestTheContractsSize(unittest.TestCase):
    @rule(R.CA_INKIND_04, R.CA_SL_05)
    def test_the_plan_row_states_what_the_transfer_states(self):
        got = _marked([_move(ik.CONTRIBUTION, "2025-06-04", 1, CALL, multiplier=10,
                             contract_size_basis="broker")])
        self.assertEqual([(r["account"], r["multiplier"], r["contract_size_basis"]) for r in got],
                         [("tfsa-outside", 10.0, "broker")])
        # None stated, or a size that was itself assumed: the row states none.
        for fields in ({}, {"multiplier": 100, "contract_size_basis": "assumed"}):
            with self.subTest(**fields):
                got = _marked([_move(ik.CONTRIBUTION, "2025-06-04", 1, CALL, **fields)])
                self.assertNotIn("multiplier", got[0])
        # A share has no contract size.
        self.assertNotIn("multiplier", _marked([_move(ik.CONTRIBUTION, "2025-06-04", 20, multiplier=1)])[0])

    @rule(R.CA_INKIND_04, R.CA_SL_05)
    def test_the_loss_is_denied_on_the_contracts_shares(self):
        # A loss of 80.00 on 20 shares, and a contract on 10 of them.
        plan = [tx("BUYSELL", r["date"], CALL, r["quantity"], 0, currency="CAD", account=r["account"],
                   type=r["type"], multiplier=r["multiplier"])
                for r in _marked([_move(ik.CONTRIBUTION, "2025-06-04", 1, CALL, multiplier=10)])]
        res, _said = run_books([trade("2025-01-06", 20, 200), trade("2025-06-03", -20, 120)], plan)
        self.assertEqual(denied(res), 40.0)

    @rule(R.CA_INKIND_05, R.CA_SL_05)
    def test_contracts_come_back_at_the_size_they_went_at(self):
        got = _marked([_move(ik.CONTRIBUTION, "2025-06-04", 2, CALL, multiplier=10),
                       _move(ik.WITHDRAWAL, "2025-06-20", 1, CALL)])
        self.assertEqual([(r["quantity"], r["multiplier"]) for r in got], [(2.0, 10.0), (-1.0, 10.0)])

    @rule(R.CA_INKIND_04)
    def test_a_plan_in_the_project_whose_transfers_are_kept_out(self):
        def plan(**fields):
            return ik.Leg("tfsa", "generic", {"action": "TRANSFER", "symbol": CALL, "quantity": 1,
                                              "date": "2025-06-04", **fields}, CALL, "tfsa")
        def size(leg, rows=()):
            return _marked([_move(ik.CONTRIBUTION, "2025-06-04", 1, CALL, leg, multiplier=10)],
                           rows)[-1].get("multiplier")
        self.assertEqual(size(plan()), 10.0)
        self.assertEqual(size(plan(multiplier=50)), 50.0)       # (its own row's first)
        # Its own rows of the contract state none: one holding, read at one size.
        self.assertIsNone(size(plan(), [{"action": "BUYSELL", "account": "tfsa", "symbol": CALL,
                                         "quantity": 1, "date": "2025-01-06"}]))


class TestASplitBeforeTheWithdrawal(unittest.TestCase):
    @rule(R.CA_INKIND_05, R.CA_SL_02)
    def test_all_of_it_comes_back(self):
        went, back = _move(ik.CONTRIBUTION, "2025-06-03", 20), "2025-06-23"
        for name, splits, qty, want in (
                ("no split", [], 20, -20.0),
                ("2 for 1", [_split("2025-06-10", 2)], 40, -40.0),
                ("on the withdrawal's day", [_split(back, 2)], 40, -40.0),
                ("on the contribution's day: they went as new shares", [_split("2025-06-03", 2)], 20, -20.0),
                ("after the withdrawal", [_split("2025-06-25", 2)], 20, -20.0),
                ("booked by two accounts", [_split("2025-06-10", 2), {**_split("2025-06-11", 2),
                                                                      "account": "margin2"}], 40, -40.0),
                ("two splits", [_split("2025-06-10", 2), _split("2025-06-16", 3)], 120, -120.0),
                ("1 for 2", [_split("2025-06-10", 0.5)], 10, -10.0),
                ("half of it", [_split("2025-06-10", 2)], 20, -20.0),
                # Never more than the plan holds.
                ("more than it holds", [_split("2025-06-10", 2)], 50, -40.0),
                ("1 for 2, the old number", [_split("2025-06-10", 0.5)], 20, -10.0),
                ("another share's split", [_split("2025-06-10", 2, "ZXQ.TO")], 40, -20.0)):
            with self.subTest(name):
                self.assertEqual(_units([went, _move(ik.WITHDRAWAL, back, qty)], taxable=splits),
                                 [20.0, want])
        # The registered accounts' book shows the split.
        self.assertEqual(_units([went, _move(ik.WITHDRAWAL, back, 40)], rows=[_split("2025-06-10", 2)]),
                         [20.0, -40.0])

    @rule(R.CA_INKIND_05, R.CA_SL_02)
    def test_two_withdrawals_and_a_new_ticker(self):
        went = _move(ik.CONTRIBUTION, "2025-06-03", 20)
        self.assertEqual(_units([went, _move(ik.WITHDRAWAL, "2025-06-05", 5),
                                 _move(ik.WITHDRAWAL, "2025-06-23", 40)],
                                taxable=[_split("2025-06-10", 2)]), [20.0, -5.0, -30.0])
        self.assertEqual(_units([went, _move(ik.WITHDRAWAL, "2025-06-23", 40, "ZXQ.TO")],
                                taxable=[_split("2025-06-10", 2, new="ZXQ.TO")]), [20.0, -40.0])


class TestTheRun(unittest.TestCase):
    """20 bought at 10.00 and sold at 6.00 on June 2: a loss of 80.00."""

    def _books(self, td, trades, transfers):
        rows = "".join(f"{d},{d},TF6,{s},SAMPLE TRANSFER,{q},0,0,0,0,CAD,Transfers,99900099,Margin\n"
                       for d, s, q in transfers)
        root = _project(Path(td) / "p", {"margin": 'type = "taxable"'},
                        {"inputs/margin/qt.csv": _QH + rows, "inputs/margin/t.tt": trades})
        _run(self, root)
        return root

    @rule(R.CA_INKIND_05, R.CA_SL_02)
    def test_a_split_between_the_contribution_and_the_withdrawal(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._books(td, (
                f"BUYSELL 2025-01-06 09:30:00 {Z} 40 CAD 10 400 0\n"
                f"BUYSELL 2025-06-02 09:30:00 {Z} -20 CAD 6 120 0\n"
                f"SPLIT 2025-06-10 09:00:00 {Z} {Z} 2\n"
                f"INKIND 2025-06-03 {Z} -20 CAD 10 plan=tfsa\n"
                f"INKIND 2025-06-23 {Z} 40 CAD 5 plan=tfsa\n"
                f"BUYSELL 2025-06-24 09:30:00 {Z} -40 CAD 5 200 0\n"),
                [("2025-06-03", Z, -20), ("2025-06-23", Z, 40)])
            plan = [r for r in json.loads((root / "work/sheltered_base.json").read_text())["transactions"]
                    if r["account"] == "tfsa-outside"]
            self.assertEqual([r["quantity"] for r in plan], [20.0, -40.0])
            self.assertEqual(_totals(root)["gain_13200"], -80.0)


if __name__ == "__main__":
    unittest.main()
