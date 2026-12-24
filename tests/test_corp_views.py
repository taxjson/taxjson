"""`tjs spinoffs` / `tjs splits` (lib/corp_views)."""
import unittest

from taxjson.lib.corp_views import (render_spinoffs, render_splits,
                                    spinoffs, splits)
from taxjson.bin.taxjson_corp_actions import extractor_for
from _support.corp_views import _proj, _row, EV, SPIN_DESC, SUMMARY


def _blended(root, dates):
    """The account's filing books split from the blended pass, whose
    document carries `dates` as its `split_dates` (as `tjs run` writes
    them: lib/positions_check `split_dates_of`)."""
    import json
    from pathlib import Path
    Path(root, "work", "m_gains_wash.json").write_text(json.dumps(
        {"transactions": [], "metadata": {"split_from": "blended taxable pass"}}))
    Path(root, "work", ".blend_gains_wash.json").write_text(json.dumps(
        {"transactions": [], "split_dates": dates}))


class TestSpinoffs(unittest.TestCase):
    def test_zero_value_flagged_with_broker_value(self):
        rows = [_row("BUYSELL", "2024-01-02", "PRNT.US", 80, 13000),
                _row("DIVIDEND", "2024-05-13", "SPNC.US", 0, 0.0,
                     corp_event_id=EV, description=SPIN_DESC),
                _row("BUYSELL", "2024-05-13", "SPNC.US", 20, 0.0,
                     corp_event_id=EV, description=SPIN_DESC)]
        # No value saved (a fmv_per_share=0 written by the user is a
        # declared $0, not a flag: features.corporate_actions.test_declared_zero_value_spinoff).
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {}, "summary": SUMMARY}})
        with td:
            doc = spinoffs(root, cfg, extractor_for=extractor_for)
        items = doc["spinoffs"]
        self.assertEqual(len(items), 1)
        s = items[0]
        self.assertEqual((s["parent"], s["child"]), ("PRNT.US", "SPNC.US"))
        self.assertEqual(s["flags"], ["ZERO-VALUE"])
        self.assertEqual(s["broker_fmv"], 0.0)   # no current broker event
        self.assertIn("ZERO-VALUE", "\n".join(render_spinoffs(doc)))
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {"fmv_per_share": 0.0}, "summary": SUMMARY}})
        with td:
            doc = spinoffs(root, cfg, extractor_for=extractor_for)
        self.assertEqual(doc["spinoffs"][0]["flags"], [])
        self.assertIn("the $0 value you declared",
                      "\n".join(render_spinoffs(doc)))

    def test_valued_and_sheltered(self):
        rows = [_row("DIVIDEND", "2024-05-13", "SPNC.US", 0, 830.0,
                     corp_event_id=EV, description=SPIN_DESC),
                _row("BUYSELL", "2024-05-13", "SPNC.US", 20, 830.0,
                     corp_event_id=EV, description=SPIN_DESC)]
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {"fmv_per_share": 41.5}, "summary": SUMMARY}})
        with td:
            s = spinoffs(root, cfg, extractor_for=extractor_for)["spinoffs"][0]
        self.assertEqual(s["flags"], [])
        self.assertAlmostEqual(s["income"], 830.0)
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {"fmv_per_share": 0.0}, "summary": SUMMARY}},
            sheltered=True)
        with td:
            self.assertEqual(spinoffs(root, cfg, extractor_for=extractor_for)["spinoffs"][0]["flags"], [])

    def test_held_now_splits_on_the_date_the_engine_applied(self):
        # The child's split is the account's own copy of 2024-06-05;
        # the engine applied the event on another account's copy of
        # 06-03 (the filing books' split_dates, backlog TJ-6029): the 10
        # bought on 06-04 are not split. 20 -> 40, +10: 50 (it said 60).
        rows = [_row("BUYSELL", "2024-05-13", "SPNC.US", 20, 0.0,
                     corp_event_id=EV, description=SPIN_DESC),
                _row("BUYSELL", "2024-06-04", "SPNC.US", 10, -50.0),
                _row("SPLIT", "2024-06-05", "SPNC.US", 2.0, id="sp-m")]
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {"fmv_per_share": 1.0}, "summary": SUMMARY}})
        with td:
            held = spinoffs(root, cfg, extractor_for=extractor_for)["spinoffs"][0]["held_now"]
            self.assertEqual(held, 60.0)
            # (where a run writes it: the blended pass's document, its
            # filing books split from it)
            _blended(root, {"sp-m": {"date": "2024-06-03", "time": "00:00:00"}})
            held = spinoffs(root, cfg, extractor_for=extractor_for)["spinoffs"][0]["held_now"]
        self.assertEqual(held, 50.0)

    def test_the_walk_is_read_once_per_account(self):
        # Two spin-offs in one account: its rows are walked as the engine
        # dated its split copies once, at the first, not per spin-off.
        from unittest import mock
        import taxjson.lib.corp_views as CV
        ev2 = "20240520-prnt-spnd-0a1b"
        rows = [_row("BUYSELL", "2024-05-13", "SPNC.US", 20, 0.0,
                     corp_event_id=EV, description=SPIN_DESC),
                _row("BUYSELL", "2024-05-20", "SPND.US", 5, 0.0, corp_event_id=ev2,
                     description=SPIN_DESC.replace("SPNC", "SPND"))]
        td, root, cfg = _proj(rows, {EV: {
            "election": "taxable_deemed_dividend",
            "hints": {"fmv_per_share": 1.0}, "summary": SUMMARY}})
        with td, mock.patch.object(CV, "_walked", side_effect=CV._walked) as walked:
            doc = spinoffs(root, cfg, extractor_for=extractor_for)
        self.assertEqual(sorted(s["held_now"] for s in doc["spinoffs"]), [5.0, 20.0])
        self.assertEqual(walked.call_count, 1)

    def test_stale_election_listed_separately(self):
        rows = [_row("BUYSELL", "2024-05-13", "SPNC.US", 20, 0.0,
                     corp_event_id=EV,
                     description="Spinoff PRNT.US\u2192SPNC.US (deemed)")]
        old = "20240513-x-y-0000"
        td, root, cfg = _proj(rows, {
            EV: {"election": "taxable_deemed_dividend",
                 "hints": {"fmv_per_share": 1.0}, "summary": SUMMARY},
            old: {"election": "taxable_deemed_dividend",
                  "hints": {"fmv_per_share": 0.0},
                  "summary": "2024-05-13 spinoff: X \u2192 Y (1-for-1)"}})
        with td:
            doc = spinoffs(root, cfg, extractor_for=extractor_for)
        self.assertEqual([s["event_id"] for s in doc["spinoffs"]], [EV])
        self.assertEqual(doc["spinoffs"][0]["parent"], "PRNT.US")
        self.assertEqual([s["event_id"] for s in doc["stale"]], [old])
        self.assertIn("--reset --event " + old,
                      "\n".join(render_spinoffs(doc)))


class TestSplits(unittest.TestCase):
    def test_before_after_and_flags(self):
        rows = [_row("BUYSELL", "2024-01-02", "SPLT.US", 40, 1000),
                _row("SPLIT", "2024-06-17", "SPLT.US", 10.0),
                _row("SPLIT", "2024-06-20", "SPLT.US", 10.0),   # 2 sources
                _row("BUYSELL", "2023-01-02", "QHN.US", 15, 1000),
                _row("SPLIT", "2026-03-09", "QHN.US", 0.5),      # fraction
                _row("BUYSELL", "2023-01-02", "QTW.US", 10, 1000),
                _row("SPLIT", "2025-02-03", "QTW.US", 2.0),
                _row("SPLIT", "2025-02-12", "QTW.US", 2.0)]      # 9 days
        td, root, cfg = _proj(rows)
        with td:
            items = splits(root, cfg)
        nv = [i for i in items if i["symbol"] == "SPLT.US"]
        self.assertEqual(nv[0]["held_before"], 40)
        self.assertEqual(nv[0]["held_after"], 400)
        # Copies within a week are ONE event, applied once (GitHub #92,
        # CA-CORP-12): the second copy changes nothing, and the view no
        # longer says "applied twice".
        self.assertIn("TWO-SOURCES", nv[0]["flags"])
        self.assertNotIn("TWICE?", nv[0]["flags"])
        self.assertEqual((nv[1]["held_before"], nv[1]["held_after"]),
                         (400, 400))
        self.assertIn("applied ONCE, on 2024-06-17", " ".join(nv[1]["why"]))
        # Further apart they are two events: both apply, flagged.
        tw = [i for i in items if i["symbol"] == "QTW.US"]
        self.assertIn("TWICE?", tw[0]["flags"])
        self.assertEqual(tw[1]["held_after"], 40)
        qhn = [i for i in items if i["symbol"] == "QHN.US"][0]
        self.assertIn("FRACTION", qhn["flags"])
        self.assertIn("consolidation", "\n".join(render_splits(items)))

    def test_copies_the_engine_applied_on_another_accounts_date(self):
        # The account books the split twice (06-05, 06-07); the engine
        # applied the event on another account's copy of 06-03 and dates
        # both of these there (split_dates, backlog TJ-6029): the 10
        # bought on 06-04 are held after the split, the second copy
        # changes nothing.
        rows = [_row("BUYSELL", "2024-01-02", "SPLT.US", 40, -400.0),
                _row("BUYSELL", "2024-06-04", "SPLT.US", 10, -50.0),
                _row("SPLIT", "2024-06-05", "SPLT.US", 2.0, id="sp-a"),
                _row("SPLIT", "2024-06-07", "SPLT.US", 2.0, id="sp-b")]
        td, root, cfg = _proj(rows)
        with td:
            _blended(root, {"sp-a": {"date": "2024-06-03", "time": "00:00:00"},
                            "sp-b": {"date": "2024-06-03", "time": "00:00:00"}})
            items = splits(root, cfg)
        self.assertEqual([(i["date"], i["held_before"], i["held_after"]) for i in items],
                         [("2024-06-05", 40, 80), ("2024-06-07", 80, 80)])
        self.assertIn("applied on 2024-06-03, another account's copy of the event: "
                      "held is that day's", items[0]["why"])
        self.assertIn("applied ONCE, on 2024-06-03", " ".join(items[1]["why"]))


if __name__ == "__main__":
    unittest.main()
