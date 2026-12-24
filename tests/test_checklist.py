"""`tjs checklist` — the filing checklist with auto-detected steps and
manual marks (lib/checklist.py + the CLI wrapper)."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from taxjson.lib import checklist as cl
import _paths
from _support.filing_checklist_run_project import CFG, _project, _ctx
from taxjson.lib.sum_lines import errors_line, passed_line
from _support.filing_checklist_docs import (form_export_doc, option_boundary_doc,
                                            option_boundary_row, pending_doc,
                                            reconcile_slips_doc, sanity_doc, t1135_doc)


REPO_ROOT = _paths.REPO
# `tjs sanity --json` with seven quantity differences in one group, and the
# step's detail naming them (the checklist reads the --json, never the
# text: TJ-5676).
_SANITY_7 = (1, json.dumps(sanity_doc(
    discrepancies=[{"symbol": f"ZZ{c}.TO", "accounts": ["margin"]} for c in "ABCDEFG"],
    groups=[{"accounts": ["margin"], "paired": False}])), "")
_SANITY_7_SAID = "7 differ: ZZA.TO, ZZB.TO, ZZC.TO +4 more"


def _audit_doc(tied, mismatched=0, not_found=0, manual=0, failed=None):
    """`tjs audit --json` of `tied` + `mismatched` + `not_found` + `manual`
    dispositions, each with its tie-out as taxjson-audit writes it."""
    ties = ([{"records": 1, "ties": True}] * tied + [{"records": 1, "ties": False}] * mismatched
            + [{"records": 0, "ties": None}] * not_found
            + [{"records": 1, "ties": None, "manual": True}] * manual)
    return json.dumps({"schema_version": 1, "events": [{"id": f"g{i}", "tie_out": t}
                                                        for i, t in enumerate(ties)],
                       "failed": bool(mismatched) if failed is None else failed})


def _fmh_doc(**lists):
    """`tjs find-missing-history --json` with `lists`' rows, the rest empty."""
    return json.dumps({"schema_version": 1, "year": 2025, "accounts": None, "not_checked": [],
                       **{k: lists.get(k, []) for k in ("affects", "remove", "stale", "replaced")}})


class TestTheMissingHistoryStepReadsTheDocument(unittest.TestCase):
    """TJ-5694: the missing-history step reads `tjs find-missing-history
    --json`, never its text; what it cannot read is attention."""

    def _said(self, out, code=0):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _project(root)
            ctx = _ctx(root, {"find-missing-history": (code, out, "")})
            r = cl.d_missing_history(ctx)
        self.assertIn(["find-missing-history", "--json"], [c[:2] for c in ctx.run_sub.calls])
        return r.status, r.detail

    def test_the_rows(self):
        self.assertEqual(self._said(_fmh_doc()), ("done", "nothing affects the year"))
        self.assertEqual(self._said(_fmh_doc(affects=[
            {"symbol": "ZZA.TO", "account": "margin", "section": "truncated", "why": "rename"},
            {"symbol": "ZZB.TO", "account": "margin", "section": "zero_cost", "why": None}])),
            ("attention", "2 position(s) with missing basis affect 2025: ZZA.TO (margin; a trade "
                          "after its rename: `tjs renames`), ZZB.TO (margin)"))
        status, said = self._said(_fmh_doc(
            remove=[{"symbol": "ZZC.TO", "account": "margin", "where": "inputs/margin/hand.tt:1"}],
            stale=[{"symbol": "ZZD.TO", "account": "margin", "where": None}],
            replaced=[{"symbol": "ZZE.TO", "account": "margin", "where": None}]))
        self.assertEqual(status, "attention")
        for part in ("remove: ZZC.TO (margin, inputs/margin/hand.tt:1)", "delete: ZZD.TO (margin)",
                     "delete: ZZE.TO (margin)"):
            self.assertIn(part, said)

    def test_what_it_cannot_read_is_never_done(self):
        for out in ("AFFECTS 2025 (reworded)\nZZA.TO margin\n",
                    "",
                    json.dumps({"schema_version": 1, "affects": []}),
                    _fmh_doc(affects=[{"symbol": "ZZA.TO"}]),
                    _fmh_doc(remove=["ZZA.TO margin"])):
            with self.subTest(out=out[:60]):
                self.assertEqual(self._said(out)[0], "attention")
        self.assertEqual(self._said("", code=1)[0], "blocked")


class TestTheAuditStepReadsTheDocument(unittest.TestCase):
    """TJ-5694: the audit step reads `tjs audit --json`, never its text: a
    reworded tie-out line at exit 0 read as "done: 0 disposition(s) tied".
    What it cannot read is attention, never done."""

    def _said(self, out, code=0):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _project(root)
            ctx = _ctx(root, {"audit": (code, out, "")})
            r = cl.d_audit(ctx)
        self.assertIn(["audit", "--json"], [c[:2] for c in ctx.run_sub.calls])
        return r.status, r.detail

    def test_the_counts(self):
        self.assertEqual(self._said(_audit_doc(3)), ("done", "3 disposition(s) tied"))
        self.assertEqual(self._said(_audit_doc(3, mismatched=2), code=1),
                         ("attention", "2 disposition(s) MISMATCHED"))
        self.assertEqual(self._said(_audit_doc(3, not_found=1))[0], "attention")
        self.assertIn("1 disposition(s) not found", self._said(_audit_doc(3, not_found=1))[1])

    def test_what_it_cannot_read_is_never_done(self):
        # The text, reworded or not; a document without the dispositions,
        # or one whose tie-out has another shape; one that says it failed.
        for out in ("  pipeline tie-out (reworded)   3 tied\n",
                    json.dumps({"schema_version": 1, "dispositions": []}),
                    json.dumps({"schema_version": 1, "events": [{"tie_out": {"ok": True}}],
                                "failed": False}),
                    json.dumps({"schema_version": 1, "events": [{"tie_out": True}], "failed": False}),
                    _audit_doc(3, failed=True),
                    json.dumps({"schema_version": 1, "events": []})):
            with self.subTest(out=out[:60]):
                self.assertEqual(self._said(out)[0], "attention")
        self.assertEqual(self._said("", code=1)[0], "blocked")


class TestDetectors(unittest.TestCase):
    def test_inputs_frozen_and_stage_one(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            ctx = _ctx(root, {})
            self.assertEqual(cl.d_inputs_frozen(ctx).status, "done")
            self.assertEqual(cl.d_sheltered_inputs(ctx).status, "attention")     # rrsp folder empty
            (root / "inputs" / "rrsp" / "q.csv").write_text("x\n")
            self.assertEqual(cl.d_sheltered_inputs(ctx).status, "done")
            self.assertEqual(cl.d_crypto_inputs(ctx).status, "done")
            r = cl.d_roc_entered(ctx)
            self.assertEqual(r.status, "manual"); self.assertIn("1 ADJUST", r.detail)
            self.assertEqual(cl.d_inputs_committed(ctx).status, "attention")    # not a git repo

    def test_inputs_frozen_year_still_open_vs_january_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root, activity_to="2025-12-20")
            self.assertEqual(cl.d_inputs_frozen(_ctx(root, {}, today=date(2026, 1, 10))).status, "todo")
            self.assertEqual(cl.d_inputs_frozen(_ctx(root, {}, today=date(2026, 3, 1))).status, "attention")

    def test_run_clean_reads_validation_and_freshness(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            ctx = _ctx(root, {})
            # No full run's record: the file times called it done (TJ-5617).
            self.assertEqual(cl.d_run_clean(ctx).status, "attention")
            cl.record_input_fingerprint(root, CFG)
            self.assertEqual(cl.d_run_clean(ctx).status, "done")
            (root / "reports" / "margin.sum").write_text(errors_line(2, 2) + "\n")
            self.assertIn("2 validation error", cl.d_run_clean(ctx).detail)
            (root / "reports" / "margin.sum").write_text(passed_line("<merged>", 2) + "\n")
            (root / "work" / "pending_elections.json").write_text('{"x": 1}')
            self.assertIn("pending elections", cl.d_run_clean(ctx).detail)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root, with_reports=False)
            self.assertEqual(cl.d_run_clean(_ctx(root, {})).status, "blocked")

    def test_subcommand_backed_detectors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            # find-missing-history --json: one AFFECTS row (ZZZ.US is under
            # NOT relevant, in no list).
            fmh = _fmh_doc(affects=[{"symbol": "QZW.US", "account": "margin",
                                     "section": "truncated", "why": None}])
            audit_bad = _audit_doc(10, mismatched=1)
            audit_ok = _audit_doc(10)
            ctx = _ctx(root, {"sanity": _SANITY_7,
                              "find-missing-history": (0, fmh, ""),
                              "elections": (0, json.dumps(pending_doc()), ""),
                              "audit": (0, audit_bad, ""),
                              "option-boundary": (0, json.dumps(option_boundary_doc(rows=[
                                  option_boundary_row(action="T1-ADJ 2025: remove the 399.00 premium"),
                                  option_boundary_row(action="T1-ADJ 2025: remove the 1.00 premium")],
                                  timing="grant", since_explicit=True)), ""),
                              "t1135": (0, json.dumps(t1135_doc(filing_required=True)), ""),
                              "form-export": (0, json.dumps(form_export_doc(
                                  form="schedule3", rows=[{}],
                                  totals={"proceeds_all": 100.0, "gain_all": 10.0})), ""),
                              "sum": (0, json.dumps({"accounts": [{"account": "margin", "realized": 10.0}],
                                                     "filing": {"totals": {"proceeds": 100.0, "gain": 10.0}}}), "")})
            self.assertEqual((cl.d_sanity(ctx).status, cl.d_sanity(ctx).detail),
                             ("attention", _SANITY_7_SAID))
            r = cl.d_missing_history(ctx)
            self.assertEqual(r.status, "attention"); self.assertIn("QZW.US (margin)", r.detail); self.assertNotIn("ZZZ", r.detail)
            self.assertEqual(cl.d_elections(ctx).status, "done")
            # Output that is no JSON document is never read as clean (TJ-5676).
            garbled = _ctx(root, {"sanity": (0, "OK: tickers agree", ""),
                                  "elections": (0, "No pending elections", "")})
            for step in (cl.d_sanity, cl.d_elections):
                with self.subTest(step=step.__name__):
                    r = step(garbled)
                    self.assertEqual(r.status, "attention")
                    self.assertIn("printed no JSON document", r.detail)
            # The command it asks is `tjs elections --pending` (a fake of
            # another name would pass on the empty-output branch).
            self.assertIn(["elections", "--pending"],
                          [c[:2] for c in ctx.run_sub.calls])
            pending = _ctx(root, {"elections": (0, json.dumps(pending_doc(
                accounts={"margin": {"pending": [{"event_id": "e1"}]}})), "")})
            self.assertEqual((cl.d_elections(pending).status, cl.d_elections(pending).detail),
                             ("attention", "1 election pending: set each with `tjs elections "
                                           "ACCOUNT --set`, then `tjs run`."))
            self.assertEqual(cl.d_audit(ctx).status, "attention")
            r = cl.d_option_boundary(ctx)
            self.assertEqual(r.status, "attention"); self.assertIn("2 contract(s) require a T1-ADJ", r.detail)
            self.assertEqual(cl.d_t1135(ctx).status, "manual")
            self.assertEqual(cl.d_form_export(ctx).status, "done")
            ctx2 = _ctx(root, {"audit": (0, audit_ok, ""),
                               "option-boundary": (0, json.dumps(option_boundary_doc(
                                   timing="grant", since_explicit=True)), "")})
            self.assertEqual(cl.d_audit(ctx2).detail, "10 disposition(s) tied")
            self.assertEqual(cl.d_audit(_ctx(root, {"audit": (0, _audit_doc(9, manual=1), "")})).detail,
                             "9 disposition(s) tied; 1 sale(s) with unknown cost (no purchase in "
                             "your files) routed to manual reporting (see the form-export step)")
            self.assertEqual(cl.d_option_boundary(ctx2).status, "done")
            self.assertEqual(cl.d_t5008(ctx2).status, "todo")                     # no slip file
            (root / "inputs" / "slips").mkdir(); (root / "inputs" / "slips" / "t5008.csv").write_text("x\n")
            ctx3 = _ctx(root, {"reconcile-slips": (1, json.dumps(reconcile_slips_doc(counts={"mismatch": 3})), "")})
            r = cl.d_t5008(ctx3); self.assertEqual(r.status, "attention"); self.assertIn("t5008.csv: 3 mismatch", r.detail)
            self.assertEqual(cl.d_t5008(_ctx(root, {"reconcile-slips": (
                0, json.dumps(reconcile_slips_doc()), "")})).status, "done")
            # Its text is never read for the finding (the re-read of 2026-12-05).
            r = cl.d_t5008(_ctx(root, {"reconcile-slips": (1, "3 mismatch(es)", "")}))
            self.assertEqual(r.status, "attention")
            self.assertIn("`tjs reconcile-slips --json` printed no JSON document", r.detail)

    def test_wash_reviewed_counts_only_the_tax_year(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            r = cl.d_wash_reviewed(_ctx(root, {}))
            self.assertEqual(r.status, "done"); self.assertIn("100.00 denied", r.detail)   # 2024's permanent denial ignored
            (root / "work" / "margin_gains_wash.json").write_text(json.dumps({"transactions": [
                {"date": "2025-05-05", "disallowed_amount": 50.0, "permanently_disallowed": 50.0}]}))
            self.assertEqual(cl.d_wash_reviewed(_ctx(root, {})).status, "manual")

    def test_filed_lock_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            self.assertEqual(cl.d_filed_lock(_ctx(root, {})).status, "todo")
            (root / "filed").mkdir(); (root / "filed" / "2025.json").write_text("{}")
            # Drift is check-filed's verdict, never a word of its text (TJ-5676,
            # TJ-5720): the record it writes of how this check ended (lib/
            # project_layout filed_check_end) and its exit code. A stop or a
            # failure is no drift (S031-21); a record it could not write leaves
            # the exit code: 1 is its finding, drift or a damaged lock.
            from taxjson.lib import project_layout as _PL

            def checked(code, end, out, err):
                def sub(argv, timeout=900):
                    if end == "drifted":
                        _PL.record_filed_check(root, {2025: "drifted"})
                    elif end == "ok":
                        _PL.record_filed_check(root, {2025: "ok"})
                    elif end:
                        _PL.record_filed_check_end(root, end, "said why")
                    return (code, out, err)
                return cl.Ctx(root=root, cfg=CFG, year=2025, today=date(2026, 9, 23),
                              run_sub=sub)
            texts = (("FILED-YEAR LOCK CHECK\n", ""),
                     ("", "tjs check-filed: error: bad [settings] value\n"),
                     ("filed 2025: OK\n", "  !! filed 2025 DRIFTED vs 2025.json:\n"
                                          "Traceback (most recent call last):\n"))
            for code, end, status in ((1, "drifted", "attention"), (0, "ok", "done"),
                                      (1, _PL.FILED_CHECK_UNCHECKED, "blocked"),
                                      (2, _PL.FILED_CHECK_UNCHECKED, "blocked"),
                                      (1, _PL.FILED_CHECK_REFUSED, "blocked"),
                                      (0, _PL.FILED_CHECK_NO_LOCK, "blocked"),
                                      # an OK record and a failed exit: not done
                                      (2, "ok", "blocked"),
                                      # no record (a full disk): the exit code
                                      (1, None, "attention"), (2, None, "blocked"),
                                      (124, None, "blocked"), (0, None, "done")):
                for out, err in texts:
                    with self.subTest(code=code, end=end, out=out, err=err):
                        # (none before: a write in the same clock tick as the
                        # last one could keep its stamp)
                        (root / "work" / _PL.FILED_CHECK_STATE).unlink(missing_ok=True)
                        r = cl.d_filed_lock(checked(code, end, out, err))
                        self.assertEqual(r.status, status, r.detail)
                        if end in (_PL.FILED_CHECK_UNCHECKED, _PL.FILED_CHECK_REFUSED):
                            self.assertTrue(r.detail.endswith(": said why"), r.detail)
            self.assertEqual(cl.d_filed_lock(_ctx(root, {})).status, "done")
            self.assertEqual(cl.d_lock_committed(_ctx(root, {})).status, "attention")  # not a repo


class TestOverridesAndRender(unittest.TestCase):
    def test_evaluate_applies_marks_and_keeps_findings_visible(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            ctx = _ctx(root, {"sanity": _SANITY_7})
            cl.set_override(root, 2025, "sanity", "done", note="trades after the export")
            cl.set_override(root, 2025, "fees", "skipped")
            with self.assertRaises(KeyError):
                cl.set_override(root, 2025, "nope", "done")
            res = {r.id: r for r in cl.evaluate(ctx, quick=True, only=None)}
            self.assertEqual(res["sanity"].effective, "done")
            self.assertEqual(res["sanity"].status, "todo")                # --quick skipped the detector
            res = {r.id: r for r in cl.evaluate(ctx, only=["sanity", "fees"])}
            # A DONE mark never outranks the finding: shown [!] with the
            # mark and its note beside it, and not counted as passed.
            self.assertEqual((res["sanity"].effective, res["sanity"].finding),
                             ("attention", _SANITY_7_SAID))
            self.assertFalse(res["sanity"].passed)
            self.assertTrue(res["fees"].passed)
            text = cl.render(list(res.values()), 2025, "canada")
            # [>]: the next item (a finding to attend to).
            self.assertRegex(text, r"\[>\] +\d+\. sanity ")
            flat = " ".join(text.split())
            self.assertIn("marked done: trades after the export the detector still says: "
                          + _SANITY_7_SAID, flat)
            self.assertRegex(text, r"\[f\] +\d+\. fees ")
            self.assertIn("marked done (forced)", flat)
            cl.set_override(root, 2025, "sanity", None)
            self.assertIsNone(cl.evaluate(ctx, only=["sanity"])[0].override)
            # Marks recorded for another year are ignored, not applied.
            state = cl.load_state(root); state["year"] = 2024; cl.save_state(root, state, 2024)
            self.assertIsNone({r.id: r for r in cl.evaluate(ctx, only=["fees"])}["fees"].override)

    def test_json_and_summary_counts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            res = cl.evaluate(_ctx(root, {}), quick=True)
            self.assertEqual([r.id for r in res], cl.item_ids())
            self.assertLessEqual({s[0] for s in cl.STEPS}, set(cl.item_ids()))
            doc = cl.to_json(res, 2025, "canada")
            self.assertFalse(doc["all_passed"])
            self.assertEqual({s["id"] for s in doc["steps"]}, set(cl.item_ids()))
            text = cl.render(res, 2025, "canada", quick=True)
            self.assertTrue(text.startswith("CHECKLIST — tax year 2025 (canada) — quick:"))
            for num, name in enumerate(cl.SECTIONS, 1):
                self.assertIn(f"{num}. {name.upper()}", text)


class TestCommand(unittest.TestCase):
    def test_cli_marks_and_report(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); _project(root)
            def cli(*a):
                return subprocess.run([sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", str(root), "checklist", *a],
                                      cwd=REPO_ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            r = cli("--done", "fees", "--note", "12,303.57 interest")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("fees marked done", r.stdout)
            self.assertEqual(json.loads((root / "checklist.json").read_text())["overrides"]["fees"]["note"], "12,303.57 interest")
            r = cli("--run", "--quick", "--json")
            self.assertEqual(r.returncode, 1, r.stderr)            # open steps remain
            doc = json.loads(r.stdout)
            self.assertEqual({s["id"]: s for s in doc["steps"]}["fees"]["override"], "done")
            r = cli("--done", "bogus")
            self.assertNotEqual(r.returncode, 0); self.assertIn("unknown step", r.stderr)
            r = cli("--walk")
            self.assertNotEqual(r.returncode, 0); self.assertIn("needs a terminal", r.stderr)
            r = cli("--reset"); self.assertEqual(r.returncode, 0)
            self.assertFalse((root / "checklist.json").exists())


if __name__ == "__main__":
    unittest.main()
