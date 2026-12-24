"""taxjson-audit — the authoritative per-disposition justification.

The audit's value is its claims: every disposition joins to a parsed
broker row, the FX recomputation ties to the base books, and the
engine re-run ties to the pipeline's saved gains. These tests build a
tiny two-currency project end to end with the REAL tools (parse-less:
hand-written rows through merge2 and gains), then check both the happy
path and — more importantly — that the audit FAILS LOUDLY when the
saved gains or the base books disagree with what it derives.
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal
from pathlib import Path

from taxjson.bin.taxjson_audit import (
    build_check_index, main as audit_main,
    rate_with_provenance, _map_note)
from _support.audit_project import _tx, _write, _Project
from taxjson.lib.json_contract import SCHEMAS


class TestHappyPath(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.p = _Project(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def test_event_traces_source_fx_and_ties(self):
        text = self.p.run()
        self.assertIn("SOURCE", text)
        self.assertIn("src.json", text)
        self.assertIn("1,200.00 USD \u00d7 1.40000 = 1,680.00 CAD", text)
        self.assertIn("\u2713", text)
        self.assertIn("1/1 traced to a parsed broker row", text)
        self.assertIn("1 tied, 0 MISMATCHED, 0 not found", text)
        self.assertNotIn("FAILED", text)

    def test_rate_provenance_is_named(self):
        text = self.p.run()
        self.assertIn("exact rate for 2026-02-11", text)

    def test_summary_mode_is_one_line_per_event(self):
        text = self.p.run(["--summary"])
        events = [l for l in text.splitlines() if "AAPL.US" in l
                  and "gain=" in l]
        self.assertEqual(len(events), 1)

    def test_json_mode(self):
        text = self.p.run(["--json"])
        doc = json.loads(text)
        self.assertFalse(doc["failed"])
        self.assertEqual(len(doc["events"]), 1)
        ev = doc["events"][0]
        self.assertTrue(ev["fx"]["ties"])
        self.assertTrue(ev["tie_out"]["ties"])
        self.assertAlmostEqual(doc["total_gain"],
                               ev["gain"], places=2)
        # The --json contract (lib/json_contract): the per-account document
        # `tjs audit` merges carries its own number (UNHELD: no view).
        self.assertEqual(doc["schema_version"], SCHEMAS["taxjson-audit"])


class TestFailuresAreLoud(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.p = _Project(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def test_tampered_gains_file_fails_the_tie_out(self):
        doc = json.loads(self.p.gains.read_text())
        for t in doc["transactions"]:
            if t.get("qty") and "gain" in t:
                t["gain"] = float(t["gain"]) + 100.0
        self.p.gains.write_text(json.dumps(doc, default=str))
        text = self.p.run(expect=1)
        self.assertIn("PIPELINE TIE-OUT FAILED", text)
        self.assertIn("MISMATCHED", text)

    def test_tampered_base_book_fails_the_fx_check(self):
        # The engine consumes the tampered book too, so regenerate the
        # gains from it — isolating the FX check as the only failure.
        doc = json.loads(self.p.base.read_text())
        for t in doc["transactions"]:
            if float(t.get("quantity") or 0) < 0:
                t["net_amount"] = float(t["net_amount"]) + 7.77
        self.p.base.write_text(json.dumps(doc))
        from taxjson.engine.by_country import get_tax_rules
        from taxjson.lib.tx_load import load_transactions
        res = get_tax_rules("canada").compute_gains(
            load_transactions(self.p.base))
        self.p.gains.write_text(json.dumps(
            {"transactions": res["transactions"]}, default=str))
        text = self.p.run(expect=1)
        self.assertIn("FX cross-check FAILED", text)

    def test_missing_source_row_is_warned_not_fatal(self):
        _write(Path(self._td.name), "src.json", [])   # empty the source
        text = self.p.run()
        self.assertIn("no parsed source row found", text)
        self.assertIn("0/1 traced", text)


class TestRateProvenance(unittest.TestCase):
    # A later rate closes the span: none is taken past the last (TJ-6213).
    HIST = {"USD": {"2026-03-02": Decimal("1.41"), "2026-03-16": Decimal("1.42")}}

    def test_exact_carried_default(self):
        r, k, d = rate_with_provenance("USD", "2026-03-02", self.HIST,
                                       Decimal("1.35"))
        self.assertEqual((float(r), k, d), (1.41, "exact", "2026-03-02"))
        r, k, d = rate_with_provenance("USD", "2026-03-06", self.HIST,
                                       Decimal("1.35"))
        self.assertEqual((float(r), k, d), (1.41, "carried",
                                            "2026-03-02"))
        r, k, _ = rate_with_provenance("USD", "2026-03-09", self.HIST,
                                       Decimal("1.35"))
        self.assertEqual((float(r), k), (1.35, "default"))

    def test_agrees_with_the_converter_everywhere(self):
        # The audit's claim is that it re-derives the PIPELINE's rate:
        # the provenance walk must equal get_rate_for_date on every
        # date, including the fallback tails.
        from taxjson.bin.taxjson_convert_currency import get_rate_for_date
        from datetime import date, timedelta
        d = date(2026, 2, 20)
        while d < date(2026, 3, 20):
            ds = d.isoformat()
            mine, _k, _d = rate_with_provenance(
                "USD", ds, self.HIST, Decimal("1.35"))
            theirs = get_rate_for_date("USD", ds, self.HIST,
                                       Decimal("1.35"))
            self.assertEqual(mine, theirs, ds)
            d += timedelta(days=1)


class TestIndexing(unittest.TestCase):
    def test_map_note_names_the_rule(self):
        from collections import namedtuple
        TM = namedtuple("TM", ["glob", "tobase", "journal"])
        tmap = TM(glob={}, tobase={"BTG.US": "BTO.TO"}, journal={})
        self.assertIn("TOBASE", _map_note("BTG.US", "BTO.TO", tmap))
        self.assertEqual(_map_note("X.TO", "X.TO", tmap), "unchanged")
        # An unexplained rename still shows the rename.
        self.assertIn("->", _map_note("A.US", "B.TO", None))

    def test_check_index_skips_non_dispositions(self):
        with tempfile.TemporaryDirectory() as td:
            p = _write(Path(td), "g.json", [
                {"id": "a", "qty": 5, "gain": 1.0},
                {"id": "b", "action": "DIVIDEND"}])
            idx, labels = build_check_index([p])
            self.assertEqual(set(idx), {"a"})
            self.assertEqual(labels, ["g.json"])


class TestUsLotAggregation(unittest.TestCase):
    def test_multi_lot_sell_is_one_event_that_ties(self):
        # Two buy lots, one sell across both: US FIFO emits two lot
        # records with the SAME sell id; the audit must present one
        # event whose totals tie against the per-id aggregate.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rows = [
                _tx(quantity=10.0, price=100.0, net_amount=1000.0,
                    currency="USD", date="2026-01-05",
                    date_settle="2026-01-06"),
                _tx(quantity=10.0, price=110.0, net_amount=1100.0,
                    currency="USD", date="2026-01-12",
                    date_settle="2026-01-13"),
                _tx(quantity=-20.0, price=130.0, net_amount=2600.0,
                    currency="USD", date="2026-03-10",
                    date_settle="2026-03-11"),
            ]
            source = _write(tmp, "src.json", rows)
            base = _write(tmp, "base.json", rows)   # base == USD here
            from taxjson.engine.by_country import get_tax_rules
            from taxjson.lib.tx_load import load_transactions
            res = get_tax_rules("usa").compute_gains(
                load_transactions(base))
            lots = [t for t in res["transactions"]
                    if t.get("qty") and "gain" in t]
            self.assertEqual(len(lots), 2, "premise: two FIFO lots")
            self.assertEqual(len({t["id"] for t in lots}), 1)
            gains = tmp / "gains.json"
            gains.write_text(json.dumps(
                {"transactions": res["transactions"]}, default=str))
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = audit_main(["--country", "usa", "--year", "2026",
                                 "--base", str(base),
                                 "--base-currency", "USD",
                                 "--source", str(source),
                                 "--check", str(gains)])
            text = out.getvalue()
            self.assertEqual(rc, 0, text)
            self.assertIn("EVENT 1/1", text)
            self.assertIn("SELL 20", text)
            self.assertIn("1 tied, 0 MISMATCHED", text)


class TestOrchestratorSourceDiscovery(unittest.TestCase):
    def test_derived_books_are_never_provenance(self):
        from taxjson.lib.project_layout import _audit_source_files
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            for n in ("margin_ib.json", "margin_ib_corp.json",
                      "margin_start_pos.json",
                      "margin_base.json", "margin_gains.json",
                      "margin_gains_wash.json", "margin_raw.json",
                      "margin_raw_base.json", "margin_report.json",
                      "margin_sorted.json", "margin_merged.json",
                      "margin_filled.json"):
                (cache / n).write_text("{}")
            got = {p.name for p in _audit_source_files(cache, "margin")}
            self.assertEqual(got, {"margin_ib.json",
                                   "margin_ib_corp.json",
                                   "margin_start_pos.json"})


if __name__ == "__main__":
    unittest.main()
