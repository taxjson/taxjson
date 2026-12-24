"""TJ-5350: warn when a stock day's guessed order changes the books."""
import contextlib
import copy
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support.cli_command_runs import _tjs
from _support.rbc_rows import HDR_NOACCT, row

from taxjson.lib.pipeline import GainsRequest, run_gains
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R
from tax_rules import rule


def trade(day, quantity, price, clock="09:30:00", no_clock="file"):
    return TaxTransaction(action="BUYSELL", date=day, date_settle=day,
                          time=clock, symbol="SYN", quantity=quantity,
                          price=price, net_amount=abs(quantity) * price,
                          currency="CAD", account="m", no_clock=no_clock,
                          id=f"{day}/{clock}/{quantity}")


def book(*, closing=None, clocked=False, loss=False):
    rows = [trade("2025-01-02", 100, 2 if loss else 1, no_clock=""),
            trade("2025-03-03", 100, 1 if loss else 1.2),
            trade("2025-03-03", -100, 1 if loss else 1.3, "09:30:01")]
    if closing:
        rows.append(trade(closing, -100, 1.4, no_clock=""))
    if clocked:
        for row in rows:
            row.no_clock = ""
    return rows


def compute(rows, country="canada", **kwargs):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = run_gains(rows, req=GainsRequest(country=country, year=2025,
                          taxable=True, phantom_hint=False, **kwargs), unconverged='caller')
    return result, err.getvalue()


@rule(R.CA_DATE_14)
class TestCanadianOrder(unittest.TestCase):
    def test_gain_and_ending_cost_difference_is_said_in_either_order(self):
        for reverse in (False, True):
            rows = book()
            if reverse:
                rows[1].time, rows[2].time = rows[2].time, rows[1].time
            with self.subTest(reverse=reverse):
                _result, err = compute(rows)
                self.assertIn("same-day order:", err)
                self.assertIn("2025-03-03", err)
                self.assertIn("SYN", err)

    def test_fully_closed_in_the_same_year_is_quiet(self):
        result, err = compute(book(closing="2025-06-02"))
        self.assertAlmostEqual(result["summary"]["total_gain"], 50)
        self.assertNotIn("same-day order:", err)

    def test_intermediate_order_changes_cost_when_both_extremes_agree(self):
        rows = [trade("2025-01-02", 1, 10, no_clock=""),
                trade("2025-03-03", 1, 5),
                trade("2025-03-03", 1, 15, "09:30:01"),
                trade("2025-03-03", -1, 10, "09:30:02")]
        result, err = compute(rows)
        self.assertEqual(result["summary"]["total_gain"], 0)
        self.assertIn("same-day order:", err)
        rows[2].time, rows[3].time = rows[3].time, rows[2].time
        alternate, _ = compute(rows)
        self.assertEqual(alternate["summary"]["total_gain"], 2.5)

    def test_equal_extremes_with_untried_intermediate_orders_remain_unverified(self):
        rows = [trade("2025-01-02", 1, 10, no_clock=""),
                trade("2025-03-03", 1, 5),
                trade("2025-03-03", 1, 15, "09:30:01"),
                trade("2025-03-03", -1, 10, "09:30:02")]
        with patch("taxjson.lib.untimed_trade_order._MAX_REPLAYS", 1):
            _result, err = compute(rows)
        self.assertIn("bounded order check could not verify this day", err)

    def test_closed_next_year_still_changes_this_year(self):
        _result, err = compute(book(closing="2026-06-02"))
        self.assertIn("same-day order:", err)

    def test_denial_difference_is_said_even_with_equal_net_gain(self):
        result, err = compute(book(loss=True))
        self.assertEqual(result["summary"]["total_gain"], 0)
        self.assertIn("same-day order:", err)

    def test_real_clocks_and_single_direction_days_are_quiet(self):
        for rows in (book(clocked=True), book()[:2]):
            _result, err = compute(rows)
            self.assertNotIn("same-day order:", err)

    def test_comparison_does_not_change_rows_or_the_chosen_figures(self):
        rows = book()
        before = copy.deepcopy(rows)
        actual, err = compute(rows)
        control, _ = compute(book(clocked=True))
        self.assertEqual(actual, control)
        self.assertEqual(rows, before)
        self.assertIn("same-day order:", err)

    def test_probe_budget_exhaustion_is_said_instead_of_assumed_safe(self):
        with patch("taxjson.lib.untimed_trade_order._MAX_REPLAYS", 0):
            _result, err = compute(book())
        self.assertIn("bounded order check could not verify this day", err)

    def test_refused_alternate_warns_without_discarding_the_accepted_books(self):
        from taxjson.lib.untimed_trade_order import warn_order_sensitivity
        from unittest.mock import Mock
        rows = book()
        result, _ = compute(rows)
        before = copy.deepcopy(result)
        rules = Mock()
        rules.compute_gains.side_effect = ValueError("alternate has insufficient evidence")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            warn_order_sensitivity(rules, rows, result,
                                   GainsRequest(country="canada", year=2025), {})
        self.assertIn("could not verify an alternate trade order", err.getvalue())
        self.assertEqual(result, before)

    def test_stock_dividend_diagnostic_path_still_checks_order(self):
        rows = book()
        dividend = trade("2025-04-01", 10, 0, no_clock="")
        dividend.type = "stock_dividend"
        rows.append(dividend)
        _result, err = compute(rows)
        self.assertIn("same-day order:", err)

    def test_public_run_stamps_stock_rows_and_keeps_the_warning_at_the_end(self):
        def stock(day, quantity, price):
            return row(day, "Buy" if quantity > 0 else "Sell", "SYN", "SYN CORP",
                       quantity, price, -quantity * price, "CAD", "SYN CORP", acct=None)
        for closed in (False, True):
            with self.subTest(closed=closed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                inputs = root / "inputs" / "margin"
                inputs.mkdir(parents=True)
                (root / "taxjson.toml").write_text(
                    '[settings]\ncountry="canada"\nyear=2025\nbase_currency="CAD"\n'
                    'source_currencies=["CAD"]\nlocal_timezone="America/Toronto"\n'
                    '[accounts.margin]\ntype="taxable"\n')
                (root / "ticker.map").write_text("")
                body = ((stock("June 2, 2025", -100, 1.4) if closed else "")
                        + stock("March 3, 2025", -100, 1.3)
                        + stock("March 3, 2025", 100, 1.2)
                        + stock("January 2, 2025", 100, 1))
                (inputs / "rbc.csv").write_text(HDR_NOACCT + body)
                result = _tjs(root, "run", "--no-input")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if closed:
                    self.assertNotIn("same-day", result.stdout.lower())
                else:
                    self.assertIn("same-day", result.stdout.lower())
                    end = result.stdout.split("Before you trust these numbers", 1)[-1]
                    self.assertIn("same-day", end.lower())


@rule(R.CA_DATE_14)
class TestOrderCheckBudget(unittest.TestCase):
    """Each day has its own budget, alike fills are one fill, and a day replays its
    own symbol's rows where those give the book's figures (the code review of
    2026-11-29)."""

    def busy_days(self):
        rows = [trade("2025-01-02", 1000, 1, no_clock="")]
        for n, day in enumerate(("2025-03-03", "2025-03-04", "2025-03-05",
                                 "2025-03-06", "2025-03-07")):
            for k, quantity in enumerate((10, -10, 10, -10)):
                fill = trade(day, quantity, 1, f"09:30:0{k}")
                fill.id = f"{day}/{k}"
                rows.append(fill)
        return rows

    def test_a_busy_day_does_not_spend_the_later_days_budget(self):
        _result, err = compute(self.busy_days())
        self.assertNotIn("same-day order:", err)

    def test_alike_fills_are_tried_as_one(self):
        from taxjson.lib.untimed_trade_order import _orders
        rows = self.busy_days()[1:5]
        orders = list(_orders(rows, [0, 1, 2, 3]))
        self.assertEqual(len(orders), 5)          # 4!/(2!2!) less the export's own
        self.assertEqual(len({tuple(rows[i].quantity for i in o) for o in orders}), 5)
        many = [trade("2025-03-03", 10, 1, f"09:30:{k:02d}") for k in range(12)]
        many.append(trade("2025-03-03", -10, 1, "09:31:00"))
        self.assertEqual(len(list(_orders(many, list(range(13))))), 12)

    def test_another_symbols_rows_are_not_replayed(self):
        from taxjson.lib import untimed_trade_order as order
        rows = book()
        for n in range(40):
            other = trade(f"2025-02-{n % 27 + 1:02d}", 5, 2, no_clock="")
            other.symbol, other.id = f"ZZ{n % 4}", f"other/{n}"
            rows.append(other)
        sizes = []
        real = order._replay

        def counted(rules, replayed, options):
            sizes.append(len(replayed))
            return real(rules, replayed, options)
        with patch.object(order, "_replay", counted):
            _result, err = compute(rows)
        self.assertIn("same-day order:", err)
        self.assertEqual(set(sizes), {3})

    def test_rows_tied_to_the_symbol_are_replayed_with_it(self):
        from taxjson.lib.untimed_trade_order import _families
        rows = book()
        renamed = trade("2025-05-01", 0, 0, no_clock="")
        renamed.action, renamed.symbol, renamed.symbol_new = "SPLIT", "SYN", "SYQ"
        option = trade("2025-05-02", 1, 1, no_clock="")
        option.symbol = "SYN250620C00010000"
        other = trade("2025-05-02", 1, 1, no_clock="")
        other.symbol = "ZZQ"
        families = _families([rows + [renamed, option, other]])
        self.assertEqual(families["SYN"], families["SYQ"])
        self.assertEqual(families["SYN"], families["SYN250620C00010000"])
        self.assertNotEqual(families["SYN"], families["ZZQ"])

    def test_a_part_that_does_not_give_the_books_figures_replays_the_whole_book(self):
        from taxjson.lib import untimed_trade_order as order
        rows = book()
        other = trade("2025-02-03", 5, 2, no_clock="")
        other.symbol, other.id = "ZZQ", "other"
        rows.append(other)
        sizes = []
        real = order._replay

        def counted(rules, replayed, options):
            sizes.append(len(replayed))
            return real(rules, replayed, options)
        with patch.object(order, "_of", lambda fingerprint, symbols: None), \
                patch.object(order, "_replay", counted):
            _result, err = compute(rows)
        self.assertIn("same-day order:", err)
        self.assertEqual(sizes[-1], 4)
        self.assertEqual(sizes[0], 3)

    def test_the_work_in_all_is_bounded_and_said(self):
        with patch("taxjson.lib.untimed_trade_order._MAX_WORK", 0):
            _result, err = compute(book())
        self.assertIn("bounded order check could not verify them", err)
        self.assertIn("1 more day(s)", err)

    def test_the_days_past_the_work_limit_are_one_line_and_the_work_is_bounded(self):
        from taxjson.lib import untimed_trade_order as order
        rows = [trade("2024-01-02", 1000, 1, no_clock="")]
        for n in range(60):
            day = f"2025-{n // 20 + 3:02d}-{n % 20 + 1:02d}"
            for k, quantity in enumerate((10, -10, 10)):
                fill = trade(day, quantity, 1, f"09:30:0{k}")
                fill.id = f"{day}/{k}"
                rows.append(fill)
        replayed = []
        real = order._replay

        def counted(rules, some, options):
            replayed.append(len(some))
            return real(rules, some, options)
        with patch.object(order, "_replay", counted):
            _result, err = compute(rows)
        self.assertLessEqual(sum(replayed), order._MAX_WORK * len(rows))
        self.assertEqual(err.count("same-day order:"), 1)
        self.assertIn("more day(s)", err)

    def test_a_spin_offs_parent_and_child_are_one_family(self):
        from taxjson.lib.untimed_trade_order import _families
        parent = trade("2025-03-13", 0, 0, no_clock="")
        parent.action, parent.corp_event_id = "ADJUST", "ev8"
        child = trade("2025-03-13", 5, 2, no_clock="")
        child.symbol, child.corp_event_id = "KID", "ev8"
        families = _families([book() + [parent, child]])
        self.assertEqual(families["SYN"], families["KID"])


@rule(R.US_DATE_13)
class TestUSOrder(unittest.TestCase):
    def test_equivalent_fifo_readings_are_quiet(self):
        rows = [trade("2024-01-02", 100, 1, no_clock=""),
                trade("2025-03-03", 100, 1.2),
                trade("2025-03-03", -150, 1.3, "09:30:01")]
        _result, err = compute(rows, "usa")
        self.assertNotIn("same-day order:", err)
