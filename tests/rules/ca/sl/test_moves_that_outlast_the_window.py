"""A replacement in transit between two registered accounts when day 30 ends is
still yours (backlog TJ-6491), and so is one a registered account sent to an
account the files do not show (CA-SL-16; backlog TJ-6492): the loss it replaces
is denied, and the run names the transfer whose shares it took as still held.

The figures are s.54's words by hand: the units bought in the 61 days that
someone of yours still owns at the end of day 30, up to the units sold. Made-up
tickers and accounts.
"""
import contextlib
import copy
import io
import unittest

from taxjson.lib.pipeline import GainsRequest, run_gains, transfer_window_message
from taxjson.lib.trace_format import _report_window_lines
from taxjson.rules import ids as R
from tax_rules import rule
from tax_rules.dual import tx

Z = "ZYQ.TO"
_HEAD = "its shares are taken as still held"
_TAKEN = "taken as still held on"      # (the line of one transfer)


def _row(action, day, qty, net, account, **kw):
    return tx(action, day, kw.pop("symbol", Z), qty, net, currency="CAD", account=account, **kw)


def _buy(day, qty, account="r1", **kw):
    return _row("BUYSELL", day, qty, qty * 6, account, **kw)


def _sell(day, qty, account="r1"):
    return _row("BUYSELL", day, -qty, qty * 6, account)


def _move(day, qty, account):
    return _row("TRANSFER", day, qty, 0, account)


def _run(registered, taxable=(), **req):
    """(the run's result, what it said): 100 bought at 10.00 in 2024 and sold at
    6.00 on January 20, 2025 (day 30: February 19), a loss of 400.00."""
    book = [_row("BUYSELL", "2024-01-10", 100, 1000, "margin"),
            _row("BUYSELL", "2025-01-20", -100, 600, "margin"), *taxable]
    said = io.StringIO()
    with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
        res = run_gains(copy.deepcopy(book), copy.deepcopy(list(registered)), (),
                        GainsRequest(country="canada", year=2025, taxable=True, phantom_hint=False,
                                     **req), unconverged="caller")
    return res, said.getvalue()


def _denied(registered, taxable=(), **req):
    res, said = _run(registered, taxable, **req)
    return round(sum(float(w["amount"]) for w in res["wash_sales"]), 2), said


class TestAMoveInTransitAtDayThirty(unittest.TestCase):
    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_the_units_are_held_whenever_the_other_leg_posts(self):
        for name, rows, want in (
                ("arrives by day 30", [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                                       _move("2025-02-19", 100, "r2")], 400.0),
                ("arrives after it", [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                                      _move("2025-02-21", 100, "r2")], 400.0),
                ("sold on after day 30", [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                                          _move("2025-02-21", 100, "r2"),
                                          _sell("2025-02-24", 100, "r2")], 400.0),
                ("arrives in two parts", [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                                          _move("2025-02-18", 60, "r2"),
                                          _move("2025-02-24", 40, "r2")], 400.0),
                ("part of it sold first", [_buy("2025-01-28", 100), _sell("2025-02-10", 30),
                                           _move("2025-02-14", -70, "r1"),
                                           _move("2025-02-21", 70, "r2")], 280.0),
                ("the arrival posts first", [_buy("2025-01-28", 100), _move("2025-02-17", 100, "r2"),
                                             _move("2025-02-21", -100, "r1")], 400.0)):
            with self.subTest(name):
                self.assertEqual(_denied(rows)[0], want)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_what_is_no_replacement_stays_none(self):
        for name, rows in (
                # The older 100 are what moved, and what was sold.
                ("older units in transit", [_buy("2024-06-03", 100), _move("2025-02-14", -100, "r1"),
                                            _move("2025-02-21", 100, "r2")]),
                ("sold before the move", [_buy("2025-01-28", 100), _sell("2025-02-10", 100),
                                          _buy("2024-06-03", 50, "r2"),
                                          _move("2025-02-14", -50, "r2"),
                                          _move("2025-02-21", 50, "r1")])):
            with self.subTest(name):
                self.assertEqual(_denied(rows)[0], 0.0)

    @rule(R.CA_SL_16)
    def test_the_same_on_the_trade_date_basis(self):
        rows = [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                _move("2025-02-21", 100, "r2")]
        self.assertEqual(_denied(rows, tax_date="trade")[0], 400.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_two_plans_that_send_each_other_the_same_number(self):
        # r1's 60 of December 30 go to r2, which sends 60 older ones back and sells the
        # rest: only the 10 bought on January 15 are left of what the window bought.
        rows = [_buy("2024-06-03", 60, "r2"), _buy("2024-12-30", 60), _move("2025-01-08", -60, "r1"),
                _move("2025-01-10", 60, "r2"), _buy("2025-01-15", 10), _move("2025-02-03", -60, "r2"),
                _move("2025-02-05", 60, "r1"), _sell("2025-02-06", 60, "r2")]
        self.assertEqual(_denied(rows)[0], 40.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_a_later_arrival_is_the_later_departures(self):
        # r1's 20 of February 17 are its own on day 30 and leave on the 22nd; what it sent
        # on the 8th reached r2 that day. 60 of the window's shares are held.
        rows = [_buy("2024-07-13", 40), _buy("2025-01-22", 40), _sell("2025-01-27", 40),
                _buy("2025-01-31", 20, "r2"), _move("2025-02-03", -20, "r2"), _move("2025-02-03", 20, "r1"),
                _sell("2025-02-04", 40), _move("2025-02-08", -20, "r1"), _move("2025-02-08", 20, "r2"),
                _buy("2025-02-09", 20, "r2"), _buy("2025-02-17", 20), _move("2025-02-22", -20, "r1"),
                _move("2025-02-25", 20, "r2"), _sell("2025-02-28", 40, "r2")]
        self.assertEqual(_denied(rows)[0], 240.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_what_came_back_is_not_taken_by_a_later_move(self):
        # r2 sends 20: 10 come back, 10 reach r1. r2 sells all it has; r1 keeps its 10.
        rows = [_buy("2024-06-03", 30), _buy("2024-12-30", 60, "r2"), _move("2025-01-10", -20, "r2"),
                _move("2025-01-13", 10, "r2"), _move("2025-01-18", 10, "r1"),
                _sell("2025-02-06", 50, "r2")]
        later = [_move("2025-02-22", -40, "r1"), _move("2025-02-24", 40, "r2")]
        for more in ([], later):
            self.assertEqual(_denied([*rows, *more])[0], 40.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_an_arrival_weeks_before_a_departure_is_not_its_other_leg(self):
        # r1's 50 of January 27 and 10 of February 10 are what it sent on January 25, by
        # way of r2 for the 10; its departure of February 23 is another move.
        rows = [_buy("2024-08-04", 20), _buy("2025-01-12", 40), _move("2025-01-25", -60, "r1"),
                _move("2025-01-27", 50, "r1"), _move("2025-01-30", 10, "r2"),
                _move("2025-02-02", -10, "r2"), _move("2025-02-10", 10, "r1"),
                _sell("2025-02-13", 20), _move("2025-02-23", -20, "r1"),
                _move("2025-02-26", 10, "r1"), _move("2025-03-03", 10, "r2")]
        self.assertEqual(_denied(rows)[0], 160.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_what_an_account_took_back_is_not_on_its_way(self):
        # r1's 40 of January 28 went out on February 7, were back the next day and were
        # sold; r2's 20 are r1's older ones. r2's rows of March are another move.
        rows = [_buy("2024-11-10", 20), _buy("2025-01-28", 40), _move("2025-01-30", -20, "r1"),
                _move("2025-02-07", -40, "r1"), _move("2025-02-08", 40, "r1"), _sell("2025-02-15", 40),
                _buy("2024-10-01", 20, "r2"), _move("2025-02-02", 20, "r2")]
        out, back = _move("2025-03-01", -40, "r2"), _move("2025-03-03", 40, "r2")
        for name, more in (("nothing later", []), ("a move of r2's own", [out, back]),
                           ("r2 sends 40 outside the files", [out]), ("r2 gets 40 from outside", [back])):
            with self.subTest(name):
                denied, said = _denied([*rows, *more])
                self.assertEqual((denied, _TAKEN in said), (0.0, False))
        # 40 of them taken back and sold: the 60 that did not come back are held.
        part = [_buy("2025-01-28", 100), _move("2025-02-01", -100, "r1"), _move("2025-02-10", 40, "r1"),
                _sell("2025-02-12", 40)]
        self.assertEqual(_denied(part)[0], 240.0)
        # Taken back in full, then sent outside the files: all 100 are held there.
        whole = [_buy("2025-01-28", 100), _move("2025-02-01", -100, "r1"), _move("2025-02-04", 100, "r1")]
        denied, said = _denied([*whole, _move("2025-02-14", -100, "r1")])
        self.assertEqual((denied, _TAKEN in said), (400.0, True))


class TestAWithdrawalInKind(unittest.TestCase):
    """The plan's shares are your taxable account's purchase (CA-INKIND-05). Which
    transfer that was the rows do not say, so beside one the balances alone are read: no
    transfer is taken as held outside the files, or as on its way."""

    def _loss(self, registered, taxable):
        """(denied, of it for good, told of a transfer out) of the January 20 loss."""
        res, said = _run(registered, taxable)
        loss = next(t for t in res["transactions"] if t["date"] == "2025-01-20")
        return (float(loss["disallowed_amount"]), float(loss.get("permanently_disallowed") or 0),
                _HEAD in said)

    @staticmethod
    def _got(day, qty, kind="in_kind_withdrawal"):
        return _buy(day, qty, "margin", type=kind)

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_the_loss_is_deferred_not_lost(self):
        bought, out = _buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")
        part = _move("2025-02-14", -40, "r1")
        sold = _row("BUYSELL", "2025-02-17", -100, 600, "margin")
        for name, registered, taxable, want in (
                ("the same day", [bought, out], [self._got("2025-02-14", 100)], (400.0, 0.0, False)),
                ("some days later", [bought, out], [self._got("2025-02-18", 100)], (400.0, 0.0, False)),
                ("sold by day 30", [bought, out], [self._got("2025-02-14", 100), sold],
                 (0.0, 0.0, False)),
                ("40 withdrawn, 60 sold by the plan", [bought, _sell("2025-02-10", 60), part],
                 [self._got("2025-02-14", 40)], (160.0, 0.0, False)),
                ("40 withdrawn, 60 kept by the plan", [bought, part], [self._got("2025-02-14", 40)],
                 (400.0, 240.0, False))):
            with self.subTest(name):
                self.assertEqual(self._loss(registered, taxable), want)

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_in_transit_on_day_30_beside_a_taxable_purchase(self):
        # The taxable account holds the 100 it bought on February 10; the plan gave its own up.
        registered = [_buy("2025-01-28", 100), _move("2025-02-18", -100, "r1")]
        rebuy = _row("BUYSELL", "2025-02-10", 100, 600, "margin")
        self.assertEqual(self._loss(registered, [rebuy, self._got("2025-02-20", 100)]), (400.0, 0.0, False))

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_an_arrival_at_its_book_value_may_be_a_withdrawal_too(self):
        # No INKIND line says so; the plan's 100 reached the taxable account all the same.
        registered = [_buy("2025-01-28", 100), _move("2025-02-12", -100, "r1")]
        rebuy = _row("BUYSELL", "2025-02-10", 100, 600, "margin")
        for day in ("2025-02-13", "2025-02-21"):
            with self.subTest(day):
                self.assertEqual(self._loss(registered, [rebuy, self._got(day, 100, "transfer_book_value")]),
                                 (400.0, 0.0, False))

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_a_purchase_entered_by_hand_may_be_a_withdrawal_too(self):
        # The broker's export shows no arrival, so a .tt BUYSELL line is how the taxable
        # account's shares are entered: the plan's 100 are its own.
        registered = [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")]

        def _typed(day, qty, source="margin/own.tt"):
            return _row("BUYSELL", day, qty, 6 * qty, "margin", source=source)
        for name, taxable in (
                ("the day it left", [_typed("2025-02-14", 100)]),
                ("days later", [_typed("2025-02-18", 100, "margin/OWN.TT")]),
                ("in two parts", [_typed("2025-02-14", 60), _typed("2025-02-17", 40)]),
                ("dated as the plan bought it", [_typed("2025-01-28", 100)])):
            with self.subTest(name):
                self.assertEqual(self._loss(registered, taxable), (400.0, 0.0, False))
        for name, taxable in (("months before", [_typed("2024-03-04", 5)]),
                              ("another company's", [_row("BUYSELL", "2025-02-14", 100, 600, "margin",
                                                         symbol="ZXQ.TO", source="margin/own.tt")])):
            with self.subTest(name):
                self.assertTrue(self._loss(registered, taxable)[2])

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_beside_another_plans_transfer(self):
        new, old = _buy("2024-12-25", 30), _buy("2024-10-03", 100, "r2")
        for name, registered, got, want in (
                # r2's older 30 went outside the files, closer to the withdrawal's day.
                ("a transfer out", [new, _move("2025-02-14", -30, "r1"), old, _move("2025-02-17", -30, "r2")],
                 self._got("2025-02-17", 30), (120.0, 0.0, False)),
                ("the plan that sent it first", [
                    _buy("2025-01-28", 20, "r2"), _move("2025-02-01", -20, "r2"), _buy("2024-06-03", 20),
                    _move("2025-02-08", -20, "r1")], self._got("2025-02-05", 20), (80.0, 0.0, False)),
                # r1's 40 came from outside the files; r2's went to the taxable account.
                ("an arrival of the same number", [
                    _buy("2024-11-27", 30, "r2"), _buy("2025-01-27", 10, "r2"),
                    _move("2025-01-31", -40, "r2"), _move("2025-02-21", 40, "r1")],
                 self._got("2025-02-01", 40), (160.0, 0.0, False))):
            with self.subTest(name):
                self.assertEqual(self._loss(registered, [got]), want)

    @rule(R.CA_INKIND_05, R.CA_SL_16, R.CA_SL_10)
    def test_a_plan_that_gets_older_shares_after_it_gave_its_own_up(self):
        older = _buy("2024-10-20", 100, "r2")
        for name, registered, got, want in (
                ("weeks later", [_buy("2024-06-09", 60), _buy("2025-01-21", 40),
                                 _move("2025-02-02", -100, "r1"), _move("2025-02-17", 10, "r1")],
                 self._got("2025-02-03", 100), (400.0, 0.0, False)),
                ("the same day", [_buy("2025-01-10", 40), _move("2025-01-31", -40, "r1"), older,
                                  _move("2025-01-31", -10, "r2"), _move("2025-01-31", 10, "r1")],
                 self._got("2025-01-31", 40), (160.0, 0.0, False))):
            with self.subTest(name):
                self.assertEqual(self._loss(registered, [got]), want)


class TestATransferOutOfTheFiles(unittest.TestCase):
    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_the_units_are_still_held_and_the_run_says_so(self):
        res, said = _run([_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")])
        self.assertEqual([float(w["amount"]) for w in res["wash_sales"]], [400.0])
        self.assertEqual(res["transfers_in_loss_windows"], [{
            "kind": "out", "account": "r1", "symbol": Z, "qty": 100.0, "date": "2025-02-14",
            "loss_date": "2025-01-20", "loss_account": "margin", "day_30": "2025-02-19"}])
        self.assertNotIn("transfers_held_outside", res)
        self.assertIn(_HEAD, said)
        self.assertIn(f"r1: {Z} -100 on 2025-02-14, with no matching transfer-in in your books: taken as "
                      f"still held on 2025-02-19", said)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_only_the_units_bought_in_the_window(self):
        for name, rows, want in (
                ("older units go first", [_buy("2024-06-03", 60), _buy("2025-01-28", 100),
                                          _move("2025-02-14", -60, "r1"),
                                          _sell("2025-02-17", 100)], 0.0),
                ("part of them", [_buy("2025-01-28", 100), _move("2025-02-14", -40, "r1"),
                                  _sell("2025-02-17", 60)], 160.0),
                ("sent before the purchase", [_buy("2024-06-03", 100), _move("2025-01-10", -100, "r1"),
                                              _buy("2025-01-28", 30)], 120.0),
                ("sold, then a transfer of older ones", [_buy("2025-01-28", 50), _sell("2025-02-03", 50),
                                                         _buy("2024-06-03", 50, "r2"),
                                                         _move("2025-02-14", -50, "r2")], 0.0)):
            with self.subTest(name):
                self.assertEqual(_denied(rows)[0], want)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_a_sale_the_files_do_show_takes_them_back(self):
        # r2's arrival is not in the files (`transfers = false`), its sale is.
        denied, said = _denied([_buy("2025-01-28", 100), _move("2025-02-07", -100, "r1"),
                                _sell("2025-02-14", 100, "r2")])
        self.assertEqual(denied, 0.0)
        self.assertNotIn(_HEAD, said)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_an_arrival_of_another_number_is_not_what_was_sent(self):
        # r4 does not show its transfers: r3's 60 went to it, and r2's 90 came from it. 40
        # of what the window bought are held, all by r3.
        rows = [_buy("2024-06-05", 60, "r2"), _buy("2024-12-21", 30, "r3"), _buy("2024-12-22", 100, "r3"),
                _move("2025-01-07", -60, "r3"), _sell("2025-01-08", 30, "r3"),
                _move("2025-01-25", 90, "r2")]
        self.assertEqual(_denied(rows)[0], 160.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_an_arrival_netted_inside_another_account_may_be_what_was_sent(self):
        # r1's older 75 went outside the files; r2's went to r1, which sold them. r1's own
        # two rows net first, and leave r2's with no other side.
        def _first(back):
            return [_buy("2024-06-21", 75), _move("2025-01-23", -75, "r1"), _move(back, 75, "r1"),
                    _sell("2025-02-16", 75), _buy("2024-05-24", 75, "r2"), _buy("2025-01-07", 100, "r2"),
                    _sell("2025-01-22", 100, "r2"), _move("2025-01-31", -75, "r2")]
        second = [_buy("2024-12-30", 20), _move("2025-01-13", -20, "r1"), _buy("2024-10-21", 20, "r2"),
                  _buy("2024-12-23", 100, "r2"), _move("2025-01-14", 20, "r2"),
                  _move("2025-01-17", -20, "r2"), _sell("2025-01-21", 120, "r2")]
        for name, rows, want in (("the same day", _first("2025-01-31"), 0.0),
                                 ("10 days later", _first("2025-02-10"), 0.0),
                                 ("11 days later", _first("2025-02-11"), 300.0),
                                 ("the day after", second, 0.0)):
            with self.subTest(name):
                got, said = _denied(rows)
                self.assertEqual((got, "taken as still held on" in said), (want, want > 0.0))

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_the_arrival_may_have_come_in_parts(self):
        # The same book, and r2's 75 reach r1 as 35 and 40: netted with r1's own 75.
        def _netted(last):
            return [_buy("2024-06-21", 75), _move("2025-01-23", -75, "r1"), _move("2025-01-31", 35, "r1"),
                    _move(last, 40, "r1"), _sell("2025-02-16", 75), _buy("2024-05-24", 75, "r2"),
                    _buy("2025-01-07", 100, "r2"), _sell("2025-01-22", 100, "r2"),
                    _move("2025-01-30", -75, "r2")]
        # r2's 80 (40 older) reach r1 as 10 and 70, which r1 sold; r1's own older 40 went
        # outside the files between the two, and the pipeline nets none of them.
        loose = [_buy("2024-05-13", 40), _move("2025-01-10", -40, "r1"), _move("2025-01-09", 10, "r1"),
                 _move("2025-01-14", 70, "r1"), _sell("2025-01-21", 80), _buy("2024-09-08", 40, "r2"),
                 _buy("2024-12-28", 40, "r2"), _move("2025-01-09", -80, "r2")]
        for name, rows, want in (("netted, in two parts", _netted("2025-02-03"), 0.0),
                                 ("the second 11 days later", _netted("2025-02-10"), 300.0),
                                 ("not netted", loose, 0.0)):
            with self.subTest(name):
                denied, said = _denied(rows)
                self.assertEqual((denied, _TAKEN in said), (want, want > 0.0))

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_an_arrival_weeks_before_is_not_what_was_sent(self):
        # r1's 60 of January 3 came from r4, which does not show its transfers; r2's 60
        # went to r4, which sold them. 50 of what the window bought are held.
        rows = [_buy("2024-10-08", 60, "r4"), _move("2025-01-03", 60, "r1"), _buy("2025-01-24", 30),
                _buy("2025-02-01", 60, "r4"), _buy("2025-02-07", 60, "r2"), _move("2025-02-16", -60, "r2"),
                _sell("2025-02-17", 100, "r4")]
        self.assertEqual(_denied(rows)[0], 200.0)

    @rule(R.CA_SL_16, R.CA_SL_07)
    def test_a_short_sale_takes_none_of_the_older_ones_back(self):
        # 40 held, 20 sent out, 100 sold (20 held, 80 short), 100 bought (the cover and 20
        # new), and those 20 sold.
        for codes in (("O", "C;O", "C;O", "C"), ("", "", "", "")):
            with self.subTest(codes):
                held, short, cover, last = ({"open_close": c} for c in codes)
                rows = [_buy("2024-06-03", 40, **held), _move("2024-12-31", -20, "r1"),
                        _row("BUYSELL", "2025-01-09", -100, 600, "r1", **short),
                        _buy("2025-01-17", 100, **cover), _row("BUYSELL", "2025-01-27", -20, 120, "r1", **last)]
                self.assertEqual(_denied(rows)[0], 0.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_a_sale_of_the_same_day_in_the_order_of_the_files(self):
        # 40 older and 60 bought in the window; 40 sent out and 60 sold in one day.
        def _at(t, clock):
            t.time = clock
            return t
        rows = [_buy("2024-06-03", 40), _buy("2025-01-28", 60)]
        for first, then, want in (("09:30:00", "15:00:00", 0.0), ("15:00:00", "09:30:00", 160.0)):
            with self.subTest(first):
                denied, said = _denied([*rows, _at(_move("2025-02-06", -40, "r1"), first),
                                        _at(_sell("2025-02-06", 60), then)])
                self.assertEqual(denied, want)
                self.assertEqual(_HEAD in said, want > 0)
        # What reached the account that day, on a row after the transfer's, was there for it.
        rows = [_buy("2025-01-28", 100, "r2"), _buy("2024-06-03", 60),
                _at(_move("2025-02-06", -100, "r2"), "09:00:00"),
                _at(_move("2025-02-06", -140, "r1"), "10:00:00"),
                _at(_move("2025-02-06", 100, "r1"), "16:00:00")]
        denied, said = _denied(rows)
        self.assertEqual(denied, 400.0)
        self.assertIn(f"r1: {Z} -140 on 2025-02-06, with no matching transfer-in", said)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_a_slow_move_is_counted_once(self):
        # 40 days from leg to leg: the pipeline pairs neither.
        rows = [_buy("2025-01-02", 100), _move("2025-01-03", -100, "r1"),
                _move("2025-02-12", 100, "r2")]
        self.assertEqual(_denied(rows)[0], 400.0)
        self.assertEqual(_denied([*rows, _sell("2025-02-14", 100, "r2")])[0], 0.0)

    @rule(R.CA_SL_16)
    def test_silent_where_the_denial_does_not_rest_on_it(self):
        # r2 holds 100 bought in the window whatever became of r1's.
        denied, said = _denied([_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1"),
                                _buy("2025-01-29", 100, "r2")])
        self.assertEqual(denied, 400.0)
        self.assertNotIn(_HEAD, said)

    @rule(R.CA_SL_16, R.CA_SL_10)
    def test_said_where_only_the_part_lost_for_good_rests_on_it(self):
        # The taxable account bought 100 later: sold at the other broker, r1's would
        # leave the same 400.00 denied, and deferred.
        later = _row("BUYSELL", "2025-02-10", 100, 600, "margin")
        rows = [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")]
        for registered, lost, told in ((rows, 400.0, True),
                                       ([*rows, _sell("2025-02-17", 100)], 0.0, False)):
            res, said = _run(registered, [later])
            loss = next(t for t in res["transactions"] if t["date"] == "2025-01-20")
            self.assertEqual(float(loss["disallowed_amount"]), 400.0)
            self.assertEqual(float(loss.get("permanently_disallowed") or 0), lost)
            self.assertEqual(_HEAD in said, told)

    @rule(R.CA_SL_16, R.CA_SL_08)
    def test_a_transfer_out_takes_nothing_from_what_an_account_holds(self):
        # r1 bought 100, sold 100 and got 100 of its own back: 100 held at day 30,
        # with or without r2's transfer out of other shares.
        rows = [_buy("2025-01-28", 100), _sell("2025-02-07", 100), _move("2025-02-10", 100, "r1")]
        for more in ([], [_buy("2024-06-03", 30, "r2"), _move("2025-02-14", -30, "r2")]):
            self.assertEqual(_denied([*rows, *more])[0], 400.0)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_each_loss_is_named_with_its_own_day(self):
        # A sale at the other broker on February 25 would change the second only.
        res, said = _run([_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")], [
            _row("BUYSELL", "2024-01-11", 100, 1000, "margin"),
            _row("BUYSELL", "2025-02-10", -100, 600, "margin")])
        self.assertEqual([(x["loss_date"], x["day_30"]) for x in res["transfers_in_loss_windows"]],
                         [("2025-01-20", "2025-02-19"), ("2025-02-10", "2025-03-12")])
        self.assertIn("1 transfer out of a registered account", said)
        self.assertIn("still held on 2025-03-12, so the 2025-02-10 loss", said)

    @rule(R.CA_SL_16, R.CA_SL_02)
    def test_what_the_message_advises_changes_the_figure(self):
        # The other broker's account, by its arrival and its sale: gone by the first
        # loss's day 30, or only by the second's.
        rows = [_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")]
        for sold, want in (("2025-02-18", 0.0), ("2025-02-25", 400.0)):
            self.assertEqual(_denied([*rows, _move("2025-02-16", 100, "r2"),
                                      _sell(sold, 100, "r2")])[0], want)
        _head, lines, _text = transfer_window_message(
            [{"kind": "out", "account": "r1", "symbol": Z, "qty": 100.0, "date": "2025-02-14",
              "loss_date": "2025-01-20", "loss_account": "margin", "day_30": "2025-02-19"}], "canada")
        self.assertNotIn("in the account that sent them", lines[-1])
        self.assertIn("a TRANSFER line in and a BUYSELL line for the sale", lines[-1])

    @rule(R.CA_SL_16)
    def test_the_denials_trace_shows_a_transfer_and_the_units(self):
        res, _said = _run([_buy("2025-01-28", 100), _move("2025-02-14", -100, "r1")])
        loss = next(t for t in res["transactions"] if t["date"] == "2025-01-20")
        self.assertEqual(loss["wash_window"]["held_outside"], 100.0)
        text = "\n".join(_report_window_lines(loss, 160, ""))
        sent = next(line for line in text.splitlines() if "2025-02-14" in line)
        self.assertIn("TRANSFER", sent)
        self.assertNotIn("SELL", sent)
        self.assertIn("100.0000 units sent out with no matching transfer-in are taken as still held", text)

    @rule(R.CA_SL_16)
    def test_the_message_of_a_mixed_run(self):
        out = {"kind": "out", "account": "r1", "symbol": Z, "qty": 100.0, "date": "2025-02-14",
               "loss_date": "2025-01-20", "loss_account": "margin", "day_30": "2025-02-19"}
        arrival = {"account": "r2", "symbol": Z, "qty": 5.0, "date": "2025-02-03",
                   "loss_date": "2025-01-20", "loss_account": "margin"}
        head, lines, _text = transfer_window_message([arrival, out], "canada")
        self.assertIn("2 transfers", head)
        self.assertEqual(len(lines), 4)             # a row and an advice for each kind
        self.assertIn("record it as a BUYSELL", lines[2])
        self.assertIn("Shares sold at the other broker", lines[3])
        _head, lines, _text = transfer_window_message([arrival], "canada")
        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
