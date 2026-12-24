"""`tjs find-missing-history --json`: the rows of each AFFECTS table are the
document's `affects` items, the HELD rows its `held` list, and the rows of a
section that is no AFFECTS heading are in no list (backlog TJ-5694).

All data is synthetic."""
import unittest


class TestTheJsonRowsAreTheTables(unittest.TestCase):
    """`--json` (TJ-5694): each row of an AFFECTS table is one `affects`
    item, whatever its symbol's spelling; its detail lines (a $0-cost row's
    description, a row's why) are never rows; the rows of a section that is
    no AFFECTS heading are in no list."""

    def test_a_zero_cost_table(self):
        from types import SimpleNamespace
        from taxjson.bin import taxjson_missing_history as MH
        rows = [SimpleNamespace(symbol=s, account="margin", currency="CAD", zero_cost_qty=10.0,
                                acquisition_date="2025-01-02", in_year_dispositions=1,
                                in_year_proceeds=100.0, looks_corp_action=True,
                                description="spun off from ZZO.TO")
                for s in ("ZZN.TO", "BRK/B")]
        saved = MH._P, MH._FOUND, MH.DETAILS
        try:
            MH._P, MH._FOUND, MH.DETAILS = MH._Printer(quiet=True), {}, True
            MH._print_zero_section("AFFECTS 2025 - sold this year against a $0 basis:", rows,
                                   affects=True)
            MH._print_zero_section("NOT relevant to 2025 - sold in other years:", rows)
            found = MH._FOUND
        finally:
            MH._P, MH._FOUND, MH.DETAILS = saved
        self.assertEqual(found, {"affects": [
            {"symbol": "ZZN.TO", "account": "margin", "section": "zero_cost", "why": None},
            {"symbol": "BRK/B", "account": "margin", "section": "zero_cost", "why": None}]})

    def test_the_held_rows(self):
        # $0-cost shares still held: the HELD heading's rows, `held`.
        from types import SimpleNamespace
        from taxjson.bin import taxjson_missing_history as MH
        held = [SimpleNamespace(symbol="ZZN.TO", account="margin", currency="CAD", still_held_qty=10.0,
                                zero_cost_qty=10.0, acquisition_date="2025-01-02",
                                looks_corp_action=True, description="")]
        args = SimpleNamespace(year=2025, account=None)
        saved = MH._P, MH._FOUND, MH.DETAILS
        try:
            MH._P, MH._FOUND, MH.DETAILS = MH._Printer(quiet=True), {}, False
            MH._mh_print_found(args, [], {}, "missing_history.tt", [], [], [], held, "ACB", [])
            found = MH._FOUND
        finally:
            MH._P, MH._FOUND, MH.DETAILS = saved
        self.assertEqual(found, {"held": [{"symbol": "ZZN.TO", "account": "margin"}]})
