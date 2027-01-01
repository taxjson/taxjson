"""An option split between the write and an assignment (backlog TJ-6412). Under
grant timing the premium is a gain of the write, and an assignment takes its own
contracts' part back out of the write's record (s.49(3)). The record holds the
contracts as written; a split re-denominates the lot. The contracts assigned were
counted against the record as they stood, so one assigned of the two that one
written contract had become took the whole premium out, and the part of the
contract that then expired was in no record.

Each case is checked by hand figures and against the premium taken at the close,
which keeps no such record.

Made-up tickers, accounts and amounts.
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R

GRANT = {"option_premium_timing": "grant", "option_grant_since": 2024}


def _row(day, sym, qty, price=0.0, *, net=None, action="BUYSELL", account="A", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time=kw.pop("time", "10:00:00"),
                          symbol=sym, account=account, currency="CAD", quantity=qty, price=price,
                          net_amount=abs(qty) * price if net is None else net, **kw)


def _series(strike):
    return f"ZYQ261218C{round(strike * 1000):08d}.TO"


def _written(*premiums, day="2025-01-08", contracts=1, strike=12.0, **kw):
    """One write of `contracts` for each premium, a day apart."""
    return [_row(day[:-1] + str(int(day[-1]) + i), _series(strike), -float(contracts), net=float(p), **kw)
            for i, p in enumerate(premiums)]


def _split(day, ratio, strike):
    """The option's split into the series of the strike over `ratio`, and the shares'."""
    return [_row(day, _series(strike), ratio, action="SPLIT", symbol_new=_series(strike / ratio), time="00:00:01"),
            _row(day, "ZYQ.TO", ratio, action="SPLIT", symbol_new="", time="00:00:01")]


def _assigned(day, contracts, strike):
    return [_row(day, _series(strike), contracts, action="ASSIGN"),
            _row(day, "ZYQ.TO", -100.0 * contracts, strike, action="ASSIGN", time="10:30:00")]


def _expired(contracts, strike):
    return [_row("2026-12-18", _series(strike), contracts)]


def _gains(rows, **kw):
    with contextlib.redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains([TaxTransaction(**t.to_dict()) for t in rows], **kw)


def _grants(r):
    """Each write's record left: (its date, contracts as written, premium)."""
    return [(g["date"], round(g["qty"], 6), round(float(g["gain"]), 2))
            for g in r["transactions"] if g.get("grant")]


class TestSplitBetweenWriteAndAssignment(unittest.TestCase):
    def _check(self, rows, grants, total):
        """Bought first: 2,000 shares at 0.50 the lot of 100 (so any case has its shares)."""
        rows = [_row("2025-01-06", "ZYQ.TO", 2000.0, net=1000.0), *rows]
        r = _gains(rows, **GRANT)
        self.assertEqual(_grants(r), grants)
        self.assertAlmostEqual(r["summary"]["total_gain"], total, places=2)
        self.assertAlmostEqual(_gains(rows)["summary"]["total_gain"], total, places=2)
        return r

    @rule(R.CA_CORP_01, R.CA_OPT_01, R.CA_OPT_03, R.CA_OPT_06)
    def test_one_written_two_after_the_split_one_assigned(self):
        # 200 for one contract; two at 6 after the split. One assigned: its 100 goes
        # to the 100 shares' proceeds (600 + 100 - 25), the other's 100 stays.
        self._check([*_written(200), *_split("2025-03-03", 2.0, 12.0), *_assigned("2025-06-02", 1.0, 6.0),
                     *_expired(1.0, 6.0)], [("2025-01-08", 0.5, 100.0)], 675 + 100)

    @rule(R.CA_CORP_01, R.CA_OPT_01, R.CA_OPT_03)
    def test_the_contracts_assigned_after_a_split_are_counted_as_written(self):
        # (written, their premium, ratio, assigned, the record's contracts and
        # premium left): premium x (1 - assigned / (written x ratio)).
        for written, premium, ratio, assigned, left, kept in (
                (5, 1000, 2.0, 2.0, 4.0, 800.0),
                (5, 1000, 2.0, 6.0, 2.0, 400.0),       # 6 of the 10; more than the 5 written
                (5, 1000, 2.0, 5.0, 2.5, 500.0),       # as many as were written
                (4, 800, 0.5, 1.0, 2.0, 400.0),        # a consolidation: 1 of the 2
                (3, 900, 1.5, 3.0, 1.0, 300.0),        # 3 of the 4.5
                (2, 300, 3.0, 1.0, 5 / 3, 250.0),      # 1 of the 6
                (10, 500, 0.1, 0.25, 7.5, 375.0)):     # a quarter of the one contract left
            with self.subTest(written=written, ratio=ratio, assigned=assigned):
                strike = 12.0 / ratio
                shares = 1000 / 2000 / ratio                # a share's cost after the split
                self._check(
                    [*_written(premium, contracts=written), *_split("2025-03-03", ratio, 12.0),
                     *_assigned("2025-06-02", assigned, strike), *_expired(written * ratio - assigned, strike)],
                    [("2025-01-08", round(left, 6), kept)],
                    premium + 100 * assigned * (strike - shares))

    @rule(R.CA_CORP_01, R.CA_OPT_01, R.CA_OPT_03)
    def test_all_assigned_after_a_split_leaves_no_record(self):
        self._check([*_written(200), *_split("2025-03-03", 2.0, 12.0), *_assigned("2025-06-02", 2.0, 6.0)],
                    [], 1200 + 200 - 50)

    @rule(R.CA_CORP_01, R.CA_OPT_03)
    def test_a_part_assigned_before_the_split_and_a_part_after(self):
        # 4 for 800: one assigned at 12 (200 out), 3 become 6; two of them (200 out).
        self._check([*_written(800, contracts=4), *_assigned("2025-02-03", 1.0, 12.0),
                     *_split("2025-03-03", 2.0, 12.0), *_assigned("2025-06-02", 2.0, 6.0), *_expired(4.0, 6.0)],
                    [("2025-01-08", 2.0, 400.0)], 800 + (1200 - 50) + (1200 - 50))

    @rule(R.CA_CORP_01, R.CA_OPT_03)
    def test_two_splits_multiply(self):
        # 1 becomes 2, then 3 for 1: 6. Two assigned at 2: a third of the 600.
        self._check([*_written(600), *_split("2025-03-03", 2.0, 12.0), *_split("2025-04-03", 3.0, 6.0),
                     *_assigned("2025-06-02", 2.0, 2.0), *_expired(4.0, 2.0)],
                    [("2025-01-08", round(2 / 3, 6), 400.0)], 600 + 2 * (200 - 100 * 1000 / 12000))

    @rule(R.CA_CORP_01, R.CA_OPT_03)
    def test_writes_before_and_after_the_split(self):
        # 200 and 300 for one each, then 2 for 1 (4), then one more at 6 for 50. Three
        # assigned, oldest first: the first write's two and one of the second's.
        self._check([*_written(200, 300), *_split("2025-03-03", 2.0, 12.0),
                     *_written(50, day="2025-04-01", strike=6.0), *_assigned("2025-06-02", 3.0, 6.0),
                     *_expired(2.0, 6.0)],
                    [("2025-01-09", 0.5, 150.0), ("2025-04-01", 1.0, 50.0)], 550 + 3 * (600 - 25))

    @rule(R.CA_CORP_01, R.CA_OPT_01, R.CA_OPT_03)
    def test_a_buy_back_leaves_the_record_and_a_later_assignment_takes_its_part(self):
        # 2 for 400 become 4; one bought back for 30, one assigned, two expire.
        self._check([*_written(400, contracts=2), *_split("2025-03-03", 2.0, 12.0),
                     _row("2025-05-01", _series(6.0), 1.0, net=30.0), *_assigned("2025-06-02", 1.0, 6.0),
                     *_expired(2.0, 6.0)],
                    [("2025-01-08", 1.5, 300.0)], 400 - 30 + 600 - 25)

    @rule(R.CA_CORP_01, R.CA_OPT_03)
    def test_a_write_of_an_earlier_year(self):
        # The write's year keeps the premium of the contract that was not assigned.
        r = self._check([*_written(200, day="2024-11-04"), *_split("2025-03-03", 2.0, 12.0),
                         *_assigned("2025-06-02", 1.0, 6.0), *_expired(1.0, 6.0)],
                        [("2024-11-04", 0.5, 100.0)], 675 + 100)
        self.assertEqual({g["symbol"] for g in r["transactions"] if g.get("grant")}, {_series(12.0)})

    @rule(R.CA_CORP_01, R.CA_OPT_03)
    def test_a_write_whose_commission_exceeds_its_premium(self):
        # 2 for 10 less a commission of 50: a loss of 40 of the write. Split in 4, one
        # assigned: a quarter of it goes to the shares.
        r = self._check([*_written(-40, contracts=2, price=0.05, commission=50.0),
                         *_split("2025-03-03", 2.0, 12.0), *_assigned("2025-06-02", 1.0, 6.0), *_expired(3.0, 6.0)],
                        [("2025-01-08", 1.5, -30.0)], 575 - 40)
        self.assertEqual(len(r["transactions"]), 2)


if __name__ == "__main__":
    unittest.main()
