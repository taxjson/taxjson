"""Slip proceeds agree with the rebate convention and explain sub-cent gaps."""
import json
from pathlib import Path
import tempfile
import unittest

from taxjson.bin.taxjson_reconcile_slips import reconcile
from taxjson.lib.country import CANADA, USA
from taxjson.lib.slip_symbols import load_computed
from taxjson.lib.tax_forms import schedule3_disposition


class TestSlipRebatesAndPrecision(unittest.TestCase):
    def computed(self, country=CANADA, **changes):
        row = dict(date="2025-06-02", date_settle="2025-06-03",
                   symbol="ZZRT.TO", qty=-10, proceeds=120.25,
                   cost=100.0, gain=20.25, commission=0.0, fee=0.0,
                   direction="LONG", account="margin")
        row.update(changes)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "margin_gains.json"
            path.write_text(json.dumps({"transactions": [row]}), encoding="utf-8")
            computed = load_computed([path], 2025, country=country)
        return row, computed

    def test_rebate_is_left_in_net_proceeds_before_write_outlay_is_added(self):
        for commission, fee, write_outlay, expected in [
                (-1.0, 0.0, 0.0, 120.25),
                (-1.0, 0.25, 2.0, 122.25),
                (-1.0, 2.0, 2.0, 123.25),
                (1.0, 0.0, 0.0, 121.25)]:
            with self.subTest(commission=commission, fee=fee, write_outlay=write_outlay):
                row, computed = self.computed(commission=commission, fee=fee,
                                              write_outlay=write_outlay)
                self.assertEqual(schedule3_disposition(row, 2025)["proceeds"], expected)
                self.assertEqual(computed["ZZRT"]["proceeds_gross"], expected)
                slip = {"ZZRT": dict(qty=10.0, proceeds=expected, cost=None, rows=1)}
                self.assertTrue(reconcile(slip, computed, 0.001)["clean"])

    def test_us_rebate_keeps_its_existing_gross_comparison(self):
        _, computed = self.computed(USA, commission=-1.0)
        self.assertEqual(computed["ZZRT"]["proceeds_gross"], 119.25)
        self.assertEqual(computed["ZZRT"]["proceeds_net"], 120.25)

    def test_sub_cent_mismatch_explains_unrounded_comparison_in_both_countries(self):
        for country in (CANADA, USA):
            for proceeds in (100.005, 100.0099):
                with self.subTest(country=country, proceeds=proceeds):
                    _, computed = self.computed(country, proceeds=proceeds)
                    slip = {"ZZRT": dict(qty=10.0, proceeds=100.01, cost=None, rows=1)}
                    report = reconcile(slip, computed, 0.00001, country=country)
                    self.assertFalse(report["clean"])
                    detail = report["rows"][0]["detail"]
                    self.assertIn("unrounded", detail)
                    self.assertIn(str(proceeds), detail)
                    self.assertIn("100.01", detail)
                    self.assertIn("tolerance", detail)
                    self.assertTrue(reconcile(slip, computed, 0.01, country=country)["clean"])
