"""A ticker that passes from one company to another on one day (backlog TJ-6410).
Company X leaves ZWQ.TO for ZYQ.TO on 2025-02-03 and company Y leaves ZXQ.TO for
ZWQ.TO the same day. Read by the day, ZXQ.TO's shares went on through ZWQ.TO to
ZYQ.TO, so the superficial-loss rule took the two companies for one: a purchase of
Y replaced X's loss, and Y's own purchase before the day did not replace Y's loss.
The order the books apply the two renames in tells them apart, where an account
held ZWQ.TO up to the day; where the rows leave it open the books read one company,
as before, and a Warning names the first loss the other reading changes.

Made-up tickers, accounts and amounts.
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from _qa_project import console, tj
from _support.filing_coverage_project import _project
from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.lib.out import shown_topic
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R

DAY = "2025-02-03"
X = ("ZWQ.TO", "ZYQ.TO")
Y = ("ZXQ.TO", "ZWQ.TO")


def _row(day, sym, qty, price=0.0, *, account="A", action="BUYSELL", time="10:00:00", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time=time, symbol=sym, account=account,
                          currency="CAD", quantity=qty, price=price, net_amount=abs(qty) * price, **kw)


def _rename(names, *, day=DAY, ratio=1.0, account="A"):
    return _row(day, names[0], ratio, action="SPLIT", symbol_new=names[1], account=account, time="09:30:00")


def _run(rows, shel=()):
    """({(date, symbol): (gain, denied, denied for good)}, {symbol: (units, cost)}, what was said)."""
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
        r = CanadaTaxRules().compute_gains(rows, sheltered_transactions=list(shel), across_accounts=True)
    return ({(g["date"], g["symbol"]): tuple(round(float(g[k]), 2) for k in
                                             ("gain", "disallowed_amount", "permanently_disallowed"))
             for g in r["transactions"]},
            {i["symbol"]: (round(float(i["qty"]), 6), round(float(i["total_cost"]), 2)) for i in r["inventory"]},
            said.getvalue())


class TestTwoCompaniesOneTickerOneDay(unittest.TestCase):
    def _check(self, rows, gains, held, shel=()):
        got, inv, said = _run(rows, shel)
        self.assertEqual(got, gains)
        self.assertEqual(inv, held)
        self.assertNotIn("two renames", said)

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_registered_replacement_of_the_company_that_left(self):
        # The RRSP's 100 of X replace the 100 sold: 1100 - 800, all lost for good. Y's 100 cost what was paid.
        shel = [_row("2025-01-31", "ZWQ.TO", 100.0, 8.0, account="RRSP"),
                _rename(X, account="RRSP"), _rename(Y, account="RRSP")]
        for taker in (DAY, "2025-02-04"):
            with self.subTest(taker=taker):
                self._check([_row("2025-01-23", "ZWQ.TO", 100.0, 11.0), _row("2025-02-01", "ZXQ.TO", 100.0, 9.0),
                             _rename(X), _rename(Y, day=taker), _row("2025-02-04", "ZYQ.TO", -100.0, 8.0)],
                            {("2025-02-04", "ZYQ.TO"): (0.0, 300.0, 300.0)}, {"ZWQ.TO": (100.0, 900.0)}, shel)

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_a_registered_replacement_of_the_company_that_took_the_ticker(self):
        self._check([_row("2025-01-02", "ZWQ.TO", 100.0, 10.0), _row("2025-01-06", "ZXQ.TO", 100.0, 10.0),
                     _rename(X), _rename(Y), _row("2025-02-05", "ZWQ.TO", -100.0, 8.0)],
                    {("2025-02-05", "ZWQ.TO"): (0.0, 200.0, 200.0)}, {"ZYQ.TO": (100.0, 1000.0)},
                    [_row("2025-01-20", "ZXQ.TO", 100.0, 9.0, account="RRSP")])

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_taxable_replacement_takes_the_addition(self):
        # 50 of X sold at 8 (cost 11) and 50 bought at 8: 150 joins X's cost, 550 + 400 + 150.
        self._check([_row("2025-01-02", "ZWQ.TO", 100.0, 11.0), _row("2025-01-06", "ZXQ.TO", 100.0, 5.0),
                     _rename(X), _rename(Y), _row("2025-02-04", "ZYQ.TO", -50.0, 8.0),
                     _row("2025-02-10", "ZYQ.TO", 50.0, 8.0)],
                    {("2025-02-04", "ZYQ.TO"): (0.0, 150.0, 0.0)},
                    {"ZYQ.TO": (100.0, 1100.0), "ZWQ.TO": (100.0, 500.0)})

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_the_other_companys_purchase_replaces_nothing(self):
        for lost, bought in (("ZWQ.TO", "ZYQ.TO"), ("ZYQ.TO", "ZWQ.TO")):
            with self.subTest(lost=lost):
                self._check([_row("2024-12-02", "ZWQ.TO", 100.0, 5.0), _row("2024-12-03", "ZXQ.TO", 100.0, 5.0),
                             _rename(X), _rename(Y), _row("2025-02-05", lost, -100.0, 3.0),
                             _row("2025-02-10", bought, 50.0, 4.0)],
                            {("2025-02-05", lost): (-200.0, 0.0, 0.0)}, {bought: (150.0, 700.0)})

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_a_purchase_on_the_day_is_the_new_companys(self):
        # Both renames come before the day's trades: the RRSP's ZWQ.TO of that day is Y, not X.
        shel = [_row(DAY, "ZWQ.TO", 100.0, 9.0, account="RRSP", time="11:00:00")]
        base = [_row("2024-12-02", "ZWQ.TO", 100.0, 5.0), _row("2024-12-03", "ZXQ.TO", 100.0, 5.0),
                _rename(X), _rename(Y)]
        self._check([*base, _row("2025-02-05", "ZWQ.TO", -100.0, 3.0)],
                    {("2025-02-05", "ZWQ.TO"): (0.0, 200.0, 200.0)}, {"ZYQ.TO": (100.0, 500.0)}, shel)
        self._check([*base, _row("2025-02-05", "ZYQ.TO", -100.0, 3.0)],
                    {("2025-02-05", "ZYQ.TO"): (-200.0, 0.0, 0.0)}, {"ZWQ.TO": (100.0, 500.0)}, shel)

    @rule(R.CA_ACB_RENAME, R.CA_SL_08)
    def test_each_rename_scales_its_own_companys_shares(self):
        # Y's 100 become 200, the RRSP's 50 become 100: half the loss of 200 is denied. X's 1 for 2 scales X alone.
        self._check([_row("2025-01-02", "ZWQ.TO", 100.0, 5.0), _row("2025-01-06", "ZXQ.TO", 100.0, 5.0),
                     _rename(X, ratio=0.5), _rename(Y, ratio=2.0), _row("2025-02-05", "ZWQ.TO", -200.0, 1.5)],
                    {("2025-02-05", "ZWQ.TO"): (-100.0, 100.0, 100.0)}, {"ZYQ.TO": (50.0, 500.0)},
                    [_row("2025-01-20", "ZXQ.TO", 50.0, 5.0, account="RRSP")])

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_three_companies_and_two_tickers(self):
        self._check([_row("2025-01-02", "ZWQ.TO", 100.0, 5.0), _row("2025-01-03", "ZXQ.TO", 100.0, 5.0),
                     _row("2025-01-06", "ZTQ.TO", 100.0, 5.0), _rename(X), _rename(Y), _rename(("ZTQ.TO", "ZXQ.TO")),
                     _row("2025-02-05", "ZXQ.TO", -100.0, 3.0), _row("2025-02-06", "ZWQ.TO", -100.0, 3.0)],
                    {("2025-02-05", "ZXQ.TO"): (0.0, 200.0, 200.0), ("2025-02-06", "ZWQ.TO"): (-200.0, 0.0, 0.0)},
                    {"ZYQ.TO": (100.0, 500.0)}, [_row("2025-01-20", "ZTQ.TO", 100.0, 5.0, account="RRSP")])


class TestOneDayLeftOpen(unittest.TestCase):
    """The rows leave open one company or two: read as one, and a loss that turns on it is named."""

    def _names(self, said, sold):
        """The one Warning names `sold`, whole at width 80, and says what to check."""
        first, *rest = [ln for ln in said.split("warning: ") if ln.startswith("ATTENTION: two renames: ")][0].split("\n")
        self.assertEqual(said.count("two renames: "), 1)
        self.assertEqual(first, f"ATTENTION: two renames: {sold} may be wrong (ZWQ.TO)")
        self.assertLessEqual(len("Warning: " + shown_topic(first)), 80)
        self.assertIn("On 2025-02-03 ZWQ.TO was renamed ZYQ.TO and ZXQ.TO was renamed ZWQ.TO", rest[0])
        self.assertIn("Nothing you can write in the project settles which. Check the companies' notices", " ".join(rest))

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_one_company_listed_the_wrong_way_round(self):
        # ZXQ.TO, ZWQ.TO, ZYQ.TO is one company; ZWQ.TO is another's the year before, three weeks later, or
        # is the new ticker booked early. 300 is replaced by the 100 bought at 8: denied, 800 + 300.
        lost = [_row("2025-01-09", "ZXQ.TO", 100.0, 11.0), _row("2025-01-28", "ZXQ.TO", -100.0, 8.0)]
        shel = [_row("2024-11-01", "ZXQ.TO", 10.0, 10.0, account="RRSP"),
                _rename(X, account="RRSP"), _rename(Y, account="RRSP")]
        again = _row("2025-02-10", "ZYQ.TO", 100.0, 8.0)
        late = _row("2025-02-20", "ZWQ.TO", 50.0, 20.0)
        for label, rows, context, other in (
                ("the year before", [_row("2024-10-01", "ZWQ.TO", 50.0, 20.0), _row("2024-10-15", "ZWQ.TO", -50.0, 21.0),
                                     *lost, again], shel, {}),
                ("after", [*lost, again, late], shel, {"ZWQ.TO": (50.0, 1000.0)}),
                ("booked early", [*lost, _row("2025-01-30", "ZWQ.TO", 100.0, 8.0), _rename(X), _rename(Y), late], (),
                 {"ZWQ.TO": (50.0, 1000.0)})):
            with self.subTest(label):
                gains, inv, said = _run(rows, context)
                self.assertEqual(gains[("2025-01-28", "ZXQ.TO")], (0.0, 300.0, 0.0))
                self.assertEqual(inv, {"ZYQ.TO": (100.0, 1100.0), **other})
                self._names(said, "ZXQ.TO loss settled 2025-01-28")

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_the_first_loss_that_turns_on_it(self):
        # Y's rename first: the pools join in ZYQ.TO. Nothing of X is bought within 30 days of the loss of 01-10.
        rows = [_row("2024-11-04", "ZWQ.TO", 150.0, 5.0), _row("2025-01-06", "ZXQ.TO", 100.0, 6.0),
                _row("2025-01-10", "ZWQ.TO", -50.0, 4.0),
                _rename(Y), _rename(X), _row("2025-02-05", "ZYQ.TO", -100.0, 3.0), _row("2025-02-20", "ZYQ.TO", 50.0, 3.0)]
        _gains, inv, said = _run(rows)
        self.assertEqual(inv["ZYQ.TO"][0], 150.0)
        self._names(said, "ZYQ.TO loss settled 2025-02-05")

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_no_word_where_no_loss_turns_on_it(self):
        base = [_row("2024-11-04", "ZWQ.TO", 100.0, 5.0), _row("2024-11-05", "ZXQ.TO", 100.0, 5.0),
                _rename(Y), _rename(X)]
        for extra in ([_row("2025-02-05", "ZYQ.TO", -100.0, 6.0)], [_row("2024-12-02", "ZWQ.TO", -100.0, 4.0)],
                      [_row("2025-02-04", "ZVQ.TO", 100.0, 5.0), _row("2025-02-05", "ZVQ.TO", -100.0, 4.0)]):
            self.assertNotIn("two renames", _run([*base, *extra])[2])
        # ZWQ.TO held 5 days before the day: open. The loss of June and its rebuy read the same either way.
        gains, inv, said = _run([
            _row("2025-01-23", "ZXQ.TO", 100.0, 9.0), _row("2025-01-29", "ZWQ.TO", 100.0, 9.5), _rename(X), _rename(Y),
            _row("2025-06-10", "ZYQ.TO", -100.0, 8.0), _row("2025-06-12", "ZYQ.TO", 100.0, 8.0)])
        self.assertEqual(gains, {("2025-06-10", "ZYQ.TO"): (0.0, 150.0, 0.0)})
        self.assertEqual(inv, {"ZWQ.TO": (100.0, 900.0), "ZYQ.TO": (100.0, 950.0)})
        self.assertNotIn("two renames", said)

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_a_loss_long_after_the_day_that_turns_on_it(self):
        # Y's rename first: 200 in ZYQ.TO at 6 on average; two companies' ZYQ.TO cost 5 each. A loss of 03-20 on it.
        _gains, _inv, said = _run([
            _row("2025-01-02", "ZWQ.TO", 100.0, 5.0), _row("2025-01-06", "ZXQ.TO", 100.0, 7.0), _rename(Y), _rename(X),
            _row("2025-03-20", "ZYQ.TO", -100.0, 3.0)])
        self._names(said, "ZYQ.TO loss settled 2025-03-20")

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_denial_that_joins_the_other_companys_cost(self):
        # Y's loss of 100 is denied either way: added to X's 50 of ZWQ.TO two days before the day, or to Y's after it.
        gains, _inv, said = _run([
            _row("2025-01-09", "ZXQ.TO", 100.0, 10.0), _row("2025-02-01", "ZXQ.TO", -50.0, 8.0),
            _row("2025-02-01", "ZWQ.TO", 50.0, 9.0), _rename(X), _rename(Y), _row("2025-02-04", "ZWQ.TO", 50.0, 10.0)])
        self.assertEqual(gains, {("2025-02-01", "ZXQ.TO"): (0.0, 100.0, 0.0)})
        self._names(said, "ZXQ.TO loss settled 2025-02-01")

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_a_name_the_books_hold_on_no_other_day(self):
        # Z's shares, only the RRSP's, become ZXQ.TO, which nothing else trades: Y's loss is denied for them as booked.
        first = ("ZVQ.TO", "ZXQ.TO")
        said = _run([_row("2025-01-06", "ZWQ.TO", 40.0, 9.0), _rename(X), _rename(Y),
                     _row("2025-02-06", "ZWQ.TO", 40.0, 9.0), _row("2025-02-20", "ZWQ.TO", -40.0, 5.0)],
                    [_row("2025-01-28", "ZVQ.TO", 40.0, 9.0, account="RRSP"),
                     *(_rename(r, account="RRSP") for r in (X, Y, first))])[2]
        self.assertIn("two renames: ZWQ.TO loss settled 2025-02-20 may be wrong (ZXQ.TO)", said)

    @rule(R.CA_ACB_RENAME)
    def test_two_tickers_swapped(self):
        # No order of the two rows keeps them apart: a loss after the day is named, one long before it is not.
        base = [_row("2024-11-04", "ZWQ.TO", 100.0, 5.0), _row("2024-11-05", "ZXQ.TO", 100.0, 5.0),
                _rename(("ZWQ.TO", "ZXQ.TO")), _rename(Y)]
        said = _run([*base, _row("2025-02-05", "ZWQ.TO", -100.0, 3.0)])[2]
        self.assertIn("two renames: ZWQ.TO loss settled 2025-02-05 may be wrong", said)
        self.assertNotIn("two renames", _run([*base, _row("2024-12-02", "ZWQ.TO", -100.0, 4.0)])[2])

    @rule(R.CA_ACB_RENAME, R.CA_SL_01)
    def test_one_company_renamed_twice_in_a_day(self):
        # ZXQ.TO, ZWQ.TO, ZYQ.TO: one company, nothing to say. The loss of 200 is replaced by the 100 of 02-10.
        rows = [_row("2024-12-02", "ZXQ.TO", 100.0, 5.0), _rename(Y), _rename(X),
                _row("2025-02-05", "ZYQ.TO", -100.0, 3.0), _row("2025-02-10", "ZYQ.TO", 100.0, 3.0)]
        gains, inv, said = _run(rows)
        self.assertEqual(gains, {("2025-02-05", "ZYQ.TO"): (0.0, 200.0, 0.0)})
        self.assertEqual(inv, {"ZYQ.TO": (100.0, 500.0)})
        self.assertNotIn("two renames", said)


class TestSaidByTheRun(unittest.TestCase):
    @rule(R.CA_ACB_RENAME)
    def test_on_the_console_once(self):
        # `tjs run`: the pass across the accounts alone sees the RRSP's rows, and says it: one line, the rest behind
        # --details. ZWQ.TO was another company's the year before.
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "proj", 2025, {"margin": "taxable", "rrsp": "sheltered"})
            (root / "inputs" / "margin" / "m.tt").write_text(
                "BUYSELL 2024-10-01 10:00:00 ZWQ.TO 50 CAD 10 500\nBUYSELL 2024-10-15 10:00:00 ZWQ.TO -50 CAD 11 550\n"
                "BUYSELL 2025-01-09 10:00:00 ZXQ.TO 50 CAD 11 550\nBUYSELL 2025-01-28 10:00:00 ZXQ.TO -50 CAD 8 400\n"
                "BUYSELL 2025-02-10 10:00:00 ZYQ.TO 50 CAD 8 400\n")
            (root / "inputs" / "rrsp" / "r.tt").write_text(
                "BUYSELL 2024-11-01 10:00:00 ZXQ.TO 10 CAD 10 100\n"
                "SPLIT 2025-02-03 09:30:00 ZWQ.TO ZYQ.TO 1\nSPLIT 2025-02-03 09:30:00 ZXQ.TO ZWQ.TO 1\n")
            said = console(tj(root, "run", "--no-input"))
            details = console(tj(root, "run", "--no-input", "--details"))
        line = "Warning: Two renames: ZXQ.TO loss settled 2025-01-28 may be wrong (ZWQ.TO)"
        self.assertIn(line, said.splitlines())
        self.assertEqual((said.count("Two renames"), details.count("Two renames")), (1, 1))
        self.assertNotIn("Nothing you can write", said)
        self.assertIn("Nothing you can write in the project settles which", details)


if __name__ == "__main__":
    unittest.main()
