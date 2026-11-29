"""Export-end positions follow the engine's shared broker CLOSE decision."""
import unittest
from datetime import date

from taxjson.lib.export_coverage import _spend_own_units, closed_later, open_positions


def trade(day, quantity, code="", **extra):
    return {"action": "BUYSELL", "date": day, "time": "10:00:00",
            "symbol": "SYN.US", "account": "margin", "quantity": quantity,
            "open_close": code, **extra}


class TestExportEndMarkedClose(unittest.TestCase):
    def positions(self, rows, day="2025-06-30"):
        return open_positions(rows, date.fromisoformat(day))

    def test_unknown_cover_does_not_supply_a_later_long(self):
        rows = [trade("2025-02-03", 10, "C"), trade("2025-03-03", 10, "O"),
                trade("2025-04-03", -10, "C")]
        self.assertEqual(self.positions(rows), [])
        self.assertEqual(self.positions(rows, "2025-02-28"), [])
        self.assertEqual(self.positions(rows, "2025-03-31"), [("SYN.US", 10.0)])

    def test_real_open_long_still_requires_the_remaining_export(self):
        rows = [trade("2025-02-03", 10, "C"), trade("2025-03-03", 10, "O"),
                trade("2025-04-03", -4, "C")]
        self.assertEqual(self.positions(rows), [("SYN.US", 6.0)])

    def test_partially_backed_cover_never_opens_the_excess(self):
        rows = [trade("2025-02-03", -4, "O"), trade("2025-03-03", 10, "C")]
        self.assertEqual(self.positions(rows), [])

    def test_unmarked_excess_is_a_real_opening(self):
        rows = [trade("2025-02-03", -4, "O"), trade("2025-03-03", 10)]
        self.assertEqual(self.positions(rows), [("SYN.US", 6.0)])

    def test_mixed_order_fills_keep_the_orders_original_backing(self):
        rows = [trade("2025-02-03", -4, "O"),
                trade("2025-03-03", 3, "C;O"), trade("2025-03-03", 3, "C;O")]
        self.assertEqual(self.positions(rows), [("SYN.US", 2.0)])
        self.assertEqual(self.positions(rows[1:]), [])

    def test_no_clock_open_then_close_uses_the_shared_backing(self):
        rows = [trade("2025-03-03", -4, "O", time="", no_clock="file"),
                trade("2025-03-03", 6, "C", time="", no_clock="file")]
        self.assertEqual(self.positions(rows), [])

    def test_split_at_the_export_boundary_scales_only_accepted_positions(self):
        split = {"action": "SPLIT", "date": "2025-03-03", "time": "12:00:00",
                 "symbol": "SYN.US", "symbol_new": "SYN.US", "quantity": 2}
        rows = [trade("2025-02-03", -4, "O"), split,
                trade("2025-03-03", 10, "C", time="15:00:00")]
        self.assertEqual(self.positions(rows), [])
        self.assertEqual(self.positions([split, rows[-1]]), [])

    def test_unbacked_option_sale_does_not_become_a_written_contract(self):
        rows = [trade("2025-03-03", -2, "C", symbol="SYN260116C00010000.US")]
        self.assertEqual(self.positions(rows), [])
        self.assertEqual(self.positions([{**rows[0], "open_close": "O"}]),
                         [("SYN260116C00010000.US", -2.0)])

    def test_unknown_cover_does_not_spend_another_brokers_later_sale(self):
        cover = trade("2025-02-03", 10, "C")
        sale = trade("2025-08-04", -10, "C")
        spent = {}
        _spend_own_units([cover, sale], spent, False)
        self.assertEqual(spent.get(id(sale), 0), 0)
        for later in ([sale], [cover, sale]):
            with self.subTest(before_cover=len(later) == 2):
                self.assertEqual(closed_later([("SYN.US", 10)], later, spent=spent.copy()),
                                 ([], [], ["SYN.US"]))

    def test_real_own_purchase_still_spends_its_later_sale(self):
        purchase = trade("2025-02-03", 10, "O")
        sale = trade("2025-08-04", -10, "C")
        spent = {}
        _spend_own_units([purchase, sale], spent, False)
        self.assertEqual(spent[id(sale)], -10)
        self.assertEqual(closed_later([("SYN.US", 10)], [sale], spent=spent),
                         ([("SYN.US", 10)], [], []))

    def test_unknown_cover_after_export_does_not_increase_earlier_holding(self):
        rows = [trade("2025-02-03", 10, "C"), trade("2025-08-04", -10, "C")]
        self.assertEqual(closed_later([("SYN.US", 10)], rows), ([], [], ["SYN.US"]))

    def test_sale_partly_spent_at_its_own_broker_can_close_the_other_brokers_units(self):
        purchase = trade("2025-02-03", 10, "O")
        sale = trade("2025-08-04", -20, "C")
        spent = {}
        _spend_own_units([purchase, sale], spent, False)
        self.assertEqual(spent[id(sale)], -10)
        self.assertEqual(closed_later([("SYN.US", 10)], [sale], spent=spent),
                         ([], [], ["SYN.US"]))

    def test_mixed_sale_then_cover_does_not_resurrect_the_other_brokers_long(self):
        earlier = trade("2025-01-02", 10, "O")
        sale = trade("2025-08-04", -20, "C;O")
        cover = trade("2025-09-03", 10, "C")
        self.assertEqual(self.positions([earlier, sale, cover], "2025-12-31"), [])
        spent = {}
        _spend_own_units([sale, cover], spent, False)
        self.assertEqual(closed_later([("SYN.US", 10)], [sale, cover], spent=spent),
                         ([], [], ["SYN.US"]))

    def test_own_units_scale_rename_and_leave_no_backing_after_fully_consumed(self):
        original = trade("2025-01-02", 5, "O")
        target = trade("2025-01-03", 4, "O", symbol="NEXT.US")
        split = {"action": "SPLIT", "date": "2025-02-03", "time": "09:00:00",
                 "symbol": "SYN.US", "symbol_new": "NEXT.US", "quantity": 2}
        sale = trade("2025-03-03", -14, "C", symbol="NEXT.US")
        unknown = trade("2025-04-03", 3, "C;O", symbol="NEXT.US")
        unknown_sale = trade("2025-05-01", -3, "C", symbol="NEXT.US")
        spent = {}
        _spend_own_units([original, target, split, sale, unknown, unknown_sale], spent, False)
        self.assertEqual([spent.get(id(r), 0) for r in
                          (original, target, sale, unknown, unknown_sale)],
                         [5.0, 4.0, -14.0, 0.0, 0.0])

    def test_same_symbol_split_and_partial_disposal_keep_the_remaining_backing(self):
        opening = trade("2025-01-02", 5, "O")
        split = {"action": "SPLIT", "date": "2025-02-03", "time": "09:00:00",
                 "symbol": "SYN.US", "symbol_new": "SYN.US", "quantity": 2}
        first = trade("2025-03-03", -4, "C")
        last = trade("2025-04-03", -6, "C")
        spent = {}
        _spend_own_units([opening, split, first, last], spent, False)
        self.assertEqual([spent[id(r)] for r in (opening, first, last)], [5.0, -4.0, -6.0])

    def test_consumed_fractional_lots_leave_no_backing_for_a_later_mixed_close(self):
        rows = [trade("2025-01-02", 0.1, "O"), trade("2025-02-03", 0.2, "O"),
                trade("2025-03-03", -0.3, "C"), trade("2025-04-03", 0.1, "C;O"),
                trade("2025-05-01", -0.1, "C")]
        spent = {}
        _spend_own_units(rows, spent, False)
        self.assertAlmostEqual(spent[id(rows[2])], -0.3)
        self.assertEqual([spent.get(id(r), 0) for r in rows[3:]], [0, 0])
