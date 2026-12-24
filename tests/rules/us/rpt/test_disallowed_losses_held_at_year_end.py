"""`tjs edge-cases` on a US project (backlog TJ-0284, also the tjs
command audit's TJ-0339): the disallowed losses carried in the positions
held at the end of the project year come from the US engine's lots at
the end of Dec 31 (`inventory_year_end`, tax-logic US-RPT-13), not from
the gains file's final inventory, so a later sale or purchase leaves
them alone.

Engine-backed: run_gains computes every row from synthetic trades
(ZZQ.US, ZZR.US; made-up amounts), written to work/ as `tjs run`
writes them; one test drives `tjs run` and `tjs edge-cases` on a
.tt project, as the audit's reproduction did.

Formerly: test_fix_us_year_end_1027
"""
import contextlib
import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

from taxjson.engine.by_country import get_tax_rules
from taxjson.lib.dispatch import python_module_argv
from taxjson.lib.edge_cases import render_text
from taxjson.lib.pipeline import GainsRequest, run_gains
import _paths
from _support.us_edge_cases import STOCK, _t, _edge

SRC = _paths.REPO / "src"
TITLE = "DENIED LOSSES CARRIED IN POSITIONS HELD AT THE END OF 2025 (1)"


# A 500.00 loss on 2025-11-17, disallowed: 10 shares bought back on
# 2025-11-20 take it into their basis (§1091(d)). At the end of 2025:
# 10 units, 500.00 deferred.
WASHED = [_t("margin", "2025-11-03", 10, -1000),
          _t("margin", "2025-11-17", -10, 500),
          _t("margin", "2025-11-20", 10, -500)]


def _deferred(edge, sym=STOCK):
    return [(r["account"], r["qty"], r["deferred"], r["as_of"])
            for r in edge["year_boundary"]["deferred_at_year_end"]
            if r["symbol"] == sym]


def _held(rows, sym=STOCK):
    return [(h.get("account"), h["qty"], h["deferred_wash"])
            for h in rows if h["symbol"] == sym]


@rule(R.US_RPT_13)
class TestUSDeferredAtYearEnd(unittest.TestCase):
    """The US engine's lots at the end of Dec 31, whatever comes after."""

    def test_next_year_partial_sale(self):
        doc, edge, text = _edge({"margin": WASHED + [
            _t("margin", "2026-02-10", -4, 320)]})
        # The final inventory is after the sale; the year end is not.
        self.assertEqual(_held(doc["inventory"]), [("margin", 6, 300.0)])
        self.assertEqual(_held(doc["inventory_year_end"]),
                         [("margin", 10, 500.0)])
        self.assertEqual(_deferred(edge),
                         [("margin", 10, 500.0, "2025-12-31")])
        (r,) = edge["year_boundary"]["deferred_at_year_end"]
        self.assertIn("500.00 of denied losses sits in the cost of the 10 "
                      "units still held at the end of 2025; it reduces",
                      r["why"])
        self.assertNotIn("end of the books", r["why"])
        # The text: the same row and reason (--details), and the row in
        # the default view.
        self.assertIn(TITLE, text)
        self.assertIn(r["why"], " ".join(text.split()))
        default = "\n".join(render_text(edge, width_=200))
        self.assertIn(TITLE, default)
        self.assertRegex(default, r"margin\s+ZZQ\.US\s+10\s+500\.00")

    def test_next_year_full_sale_keeps_the_holding(self):
        doc, edge, _ = _edge({"margin": WASHED + [
            _t("margin", "2026-02-10", -10, 800)]})
        self.assertEqual(_held(doc["inventory"]), [])
        self.assertEqual(_deferred(edge),
                         [("margin", 10, 500.0, "2025-12-31")])

    def test_next_year_purchase_is_not_counted(self):
        doc, edge, _ = _edge({"margin": WASHED + [
            _t("margin", "2026-03-02", 7, -700)]})
        self.assertEqual(_held(doc["inventory"]), [("margin", 17, 500.0)])
        self.assertEqual(_deferred(edge),
                         [("margin", 10, 500.0, "2025-12-31")])

    def test_later_rows_change_nothing(self):
        # Appending later trades outside any 2025 window leaves the year
        # end, and every figure of the year, as they were.
        alone_doc, alone, _ = _edge({"margin": WASHED})
        more_doc, more, _ = _edge({"margin": WASHED + [
            _t("margin", "2026-02-02", 4, -40, sym="ZZR.US"),
            _t("margin", "2026-03-02", -1, 100),
            _t("margin", "2026-04-01", 3, -300)]})
        self.assertEqual(alone["year_boundary"]["deferred_at_year_end"],
                         more["year_boundary"]["deferred_at_year_end"])
        self.assertEqual(alone_doc["inventory_year_end"],
                         more_doc["inventory_year_end"])
        for key in ("transactions", "wash_sales"):
            self.assertEqual(alone_doc[key], more_doc[key])

    def test_january_replacement_is_not_held_at_year_end(self):
        # A December loss whose replacement is bought in January: the
        # walk is not cut at Dec 31, so the January purchase still
        # disallows the loss, and its lot takes the basis add, but that
        # lot was not held on Dec 31.
        doc, edge, _ = _edge({"margin": [
            _t("margin", "2025-11-03", 10, -1000),
            _t("margin", "2025-12-15", -10, 500),
            _t("margin", "2026-01-05", 10, -600)]})
        (loss,) = [g for g in doc["transactions"]
                   if g.get("symbol") == STOCK and g.get("qty")]
        self.assertAlmostEqual(loss["disallowed_amount"], 500.0)
        self.assertEqual(_held(doc["inventory"]), [("margin", 10, 500.0)])
        self.assertEqual(_held(doc["inventory_year_end"]), [])
        self.assertEqual(_deferred(edge), [])
        (w,) = [w for w in edge["year_boundary"]["loss_windows"]
                if w["symbol"] == STOCK]
        self.assertEqual(w["denied"], 500.0)

    def test_next_year_loss_on_a_december_purchase(self):
        # A January loss whose replacement was bought in December: on
        # Dec 31 nothing was disallowed yet, so no 2025 position carries
        # it (the final inventory's 250.00 is a 2026 deferral).
        doc, edge, _ = _edge({"margin": [
            _t("margin", "2025-11-03", 10, -1000),
            _t("margin", "2025-12-22", 5, -400),
            _t("margin", "2026-01-05", -10, 500)]})
        self.assertEqual(_held(doc["inventory"]), [("margin", 5, 250.0)])
        self.assertEqual(_held(doc["inventory_year_end"]),
                         [("margin", 15, 0.0)])
        self.assertEqual(_deferred(edge), [])

    def test_short_lots(self):
        # A short covered at a loss and re-shorted in the window: the
        # replacement short's proceeds carry the deferral (Reg.
        # §1.1091-1(g)); covered in 2026, it is still open on Dec 31.
        doc, edge, _ = _edge({"margin": [
            _t("margin", "2025-11-03", -10, 1000),
            _t("margin", "2025-11-17", 10, -1500),
            _t("margin", "2025-11-20", -10, 1000),
            _t("margin", "2026-02-10", 10, -900)]})
        self.assertEqual(_held(doc["inventory"]), [])
        self.assertEqual(_held(doc["inventory_year_end"]),
                         [("margin", -10, 500.0)])
        self.assertEqual([(a, q, d) for a, q, d, _s in _deferred(edge)],
                         [("margin", -10, 500.0)])

    def test_blended_accounts_keep_their_own_lots(self):
        # margin's loss is washed by margin2's purchase (§1091 across
        # your accounts); margin2 sells in 2026. The split gives margin2
        # its own Dec 31 lot (FIFO is per account, US-BASIS-01).
        doc, edge, _ = _edge({
            "margin": WASHED[:2],
            "margin2": [_t("margin2", "2025-11-20", 10, -500),
                        _t("margin2", "2026-03-02", -10, 900)]})
        self.assertEqual(_held(doc["inventory"]), [])
        self.assertEqual(_deferred(edge),
                         [("margin2", 10, 500.0, "2025-12-31")])

    def test_settle_project_reads_settlement_dates(self):
        # The engine's walk runs on trade dates (US-WASH-01), but a
        # project on tax_date = "settle" reads its year end on
        # settlement dates (backlog TJ-0343; rules.us.rpt.test_settle_year_end_and_allowed_loss_reasons
        # has the sale that settles in January): no note.
        doc, edge, text = _edge({"margin": WASHED}, tax_date="settle")
        self.assertEqual(doc["inventory_year_end_basis"], "settle")
        (r,) = edge["year_boundary"]["deferred_at_year_end"]
        self.assertEqual(r["as_of"], "2025-12-31")
        self.assertIn("still held at the end of 2025;", r["why"])
        self.assertIn(r["why"], " ".join(text.split()))
        tdoc, trade, _ = _edge({"margin": WASHED})
        self.assertNotIn("inventory_year_end_basis", tdoc)
        self.assertNotIn("(by ", trade["year_boundary"]
                         ["deferred_at_year_end"][0]["why"])

    def test_no_filed_figure_changes(self):
        # The engine with and without a year end: the same rows,
        # disallowances, lots and totals; only the new key differs.
        rules = get_tax_rules("usa")
        rules.emit_replacement_stderr = False
        rows = WASHED + [_t("margin", "2025-12-15", -4, 300),
                         _t("margin", "2026-01-05", 4, -320),
                         _t("margin", "2026-02-10", -6, 480)]
        with contextlib.redirect_stderr(io.StringIO()):
            plain = rules.compute_gains(copy.deepcopy(rows),
                                        per_account_basis=True)
            ye = rules.compute_gains(copy.deepcopy(rows),
                                     per_account_basis=True,
                                     year_end="2025-12-31")
        self.assertNotIn("inventory_year_end", plain)
        self.assertEqual(_held(ye.pop("inventory_year_end")),
                         [("margin", 6, 300.0)])
        self.assertEqual(json.dumps(plain, sort_keys=True, default=str),
                         json.dumps(ye, sort_keys=True, default=str))


class TestUSRetroWash(unittest.TestCase):
    """US-005: filed snapshots cannot change the legal year of wash basis."""

    def run_book(self, books, year, dispositions=None):
        rows = [t for book in books.values() for t in book]
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            records = ()
            if dispositions is not None:
                path = Path(tmp) / "2024.json"
                original = json.dumps({"year": 2024, "dispositions": dispositions})
                path.write_text(original)
                records = (str(path),)
            doc = run_gains(copy.deepcopy(rows), [], req=GainsRequest(
                country="usa", year=year, taxable=True, tax_date="trade",
                locked_years=(2024,), locked_records=records), unconverged='caller')
            if records:
                self.assertEqual(path.read_text(), original)
        self.assertFalse(any(str(g.get("id", "")).endswith("-wash-basis")
                             for g in doc["transactions"]))
        return doc, err.getvalue()

    @rule(R.US_RPT_13, R.US_WASH_22)
    def test_basis_add_stays_in_the_sold_replacement_year_and_no_held_lot(self):
        # December: 850 proceeds minus (800 + 500 wash basis) = -450.
        # January's original loss is denied. No synthetic current-year loss.
        books = {
            "margin": [_t("margin", "2024-11-01", 10, -1000),
                       _t("margin", "2025-01-10", -10, 500),
                       _t("margin", "2025-06-02", 3, -300)],
            "margin2": [_t("margin2", "2024-12-20", 10, -800),
                        _t("margin2", "2024-12-28", -10, 850)]}
        doc, edge, _ = _edge(books, locked_years=(2024,))
        self.assertFalse(any(g.get("deemed") for g in doc["transactions"]))
        self.assertEqual(doc["summary"]["total_gain"], 0.0)
        prior, _ = self.run_book(books, 2024)
        (sale,) = prior["transactions"]
        self.assertEqual((sale["direction"], sale["cost"], sale["proceeds"], sale["gain"]),
                         ("LONG", 1300.0, 850.0, -450.0))
        self.assertEqual(_held(doc["inventory_year_end"]), [("margin", 3, 0.0)])
        self.assertEqual(_deferred(edge), [])

    @rule(R.US_WASH_22)
    def test_covered_short_proceeds_adjust_in_the_original_cover_year(self):
        # December proceeds 850 - 500 adjustment = 350; cover cost 800,
        # so the allowed loss is 450 in December 2024.
        books = {
            "margin": [_t("margin", "2024-11-01", -10, 1000),
                       _t("margin", "2025-01-10", 10, -1500)],
            "margin2": [_t("margin2", "2024-12-20", -10, 850),
                        _t("margin2", "2024-12-28", 10, -800)]}
        doc, _ = self.run_book(books, 2025)
        self.assertEqual(doc["summary"]["total_gain"], 0.0)
        prior, said = self.run_book(books, 2024)
        (sale,) = prior["transactions"]
        # Engine short storage is signed: cost = -opening proceeds,
        # proceeds = -cover cost. The report reverses those labels.
        self.assertEqual((sale["direction"], sale["cost"], sale["proceeds"],
                          sale["gain"], sale["term"]),
                         ("SHORT", -350.0, -800.0, -450.0, "SHORT_TERM"))
        self.assertIn("2024-12-28", said)
        self.assertIn("No loss is moved to a later year", said)

    @rule(R.US_WASH_22)
    def test_a_filed_rows_new_loss_is_retested_on_its_original_date(self):
        # December's adjusted loss 450 washes into the January 15 lot:
        # its basis is 900 + 450; January 10's denied loss stays 500.
        books = {
            "margin": [_t("margin", "2024-11-01", 10, -1000),
                       _t("margin", "2025-01-10", -10, 500)],
            "margin2": [_t("margin2", "2024-12-20", 10, -800),
                        _t("margin2", "2024-12-28", -10, 850),
                        _t("margin2", "2025-01-15", 10, -900)]}
        doc, _edge_doc, _ = _edge(books, locked_years=(2024,))
        self.assertEqual([(g["date"], g["raw_gain"], g["disallowed_amount"], g["gain"])
                          for g in doc["transactions"]],
                         [("2025-01-10", -500.0, 500.0, 0.0)])
        self.assertEqual([(w["date"], w["disallowed_amount"]) for w in doc["wash_sales"]],
                         [("2025-01-10", 500.0)])
        prior, _ = self.run_book(books, 2024)
        (sale,) = prior["transactions"]
        self.assertEqual((sale["raw_gain"], sale["gain"], sale["disallowed_amount"],
                          sale["is_wash_sale"]), (-450.0, 0.0, 450.0, True))
        self.assertEqual(prior["wash_sales"][0]["date"], "2024-12-28")
        self.assertEqual(_held(doc["inventory_year_end"]), [("margin2", 10, 450.0)])
        self.assertEqual(doc["inventory_year_end"][0]["total_cost"], 1350.0)

    @rule(R.US_WASH_22)
    def test_chained_adjustments_keep_their_legal_year_for_every_lock_version(self):
        # January's 500 raises margin2's December cost to 1300; its new
        # loss 450 washes into margin3, raising that cost to 1250. Thus
        # margin3's proceeds 900 leave a 350 loss in 2024, and 2025 gain 0.
        books = {
            "margin": [_t("margin", "2024-11-01", 10, -1000),
                       _t("margin", "2025-01-10", -10, 500)],
            "margin2": [_t("margin2", "2024-12-20", 10, -800),
                        _t("margin2", "2024-12-28", -10, 850)],
            "margin3": [_t("margin3", "2024-12-22", 10, -800),
                        _t("margin3", "2024-12-30", -10, 900)]}
        expected_prior = [("margin2", 1300.0, 450.0, 0.0),
                          ("margin3", 1250.0, 0.0, -350.0)]
        expected_current = [("margin", 1000.0, 500.0, 0.0)]
        # Missing, unadjusted, partly corrected, and already corrected
        # locks all compute alike. Saved records stay byte-for-byte intact.
        for costs in (None, (800.0, 800.0), (1300.0, 800.0), (1300.0, 1250.0)):
            with self.subTest(costs=costs):
                dispositions = None if costs is None else [
                    {"account": account, "symbol": STOCK, "qty": 10,
                     "date": day, "date_settle": day, "cost": cost}
                    for account, day, cost in (
                        ("margin2", "2024-12-28", costs[0]),
                        ("margin3", "2024-12-30", costs[1]))]
                for year, expected in ((2024, expected_prior), (2025, expected_current)):
                    doc, said = self.run_book(books, year, dispositions)
                    self.assertEqual(sorted((g["account"], g["cost"],
                                             g["disallowed_amount"], g["gain"])
                                            for g in doc["transactions"]), expected)
                    self.assertIn("2024-12-28", said)
                    self.assertIn("2024-12-30", said)
                    comparisons = {c["account"]: c for c in doc["prior_year_wash_review"]}
                    if costs is not None:
                        self.assertEqual(comparisons["margin2"]["difference"]["cost"],
                                         1300.0 - costs[0])
                        self.assertEqual(comparisons["margin3"]["difference"]["cost"],
                                         1250.0 - costs[1])
                    # Cost-only locks cannot establish the prior denied loss.
                    self.assertIsNone(comparisons["margin2"]["filed_totals"]["disallowed_amount"])

    @rule(R.US_WASH_22)
    def test_same_year_chain_and_damaged_locks_do_not_change_recomputation(self):
        books = {"all": [
            _t("qa", "2024-10-01", 10, -1000),
            _t("qa", "2024-12-20", -10, 500),
            _t("qb", "2024-12-01", 10, -800),
            _t("qb", "2024-12-10", -10, 850),
            _t("qc", "2024-11-20", 10, -800),
            _t("qc", "2024-11-25", -10, 900)]}
        # qa's 500 shifts to qc; qc's new 400 loss shifts to qb.
        # qb's 850 proceeds - (800 + 400) basis leaves -350 in 2024.
        expected = [("qa", 0.0, 500.0), ("qb", -350.0, 0.0), ("qc", 0.0, 400.0)]
        for changes in ({}, {"denied": None}, {"qty": "ten"}):
            with self.subTest(changes=changes):
                dispositions = [
                    dict({"account": "qc", "symbol": STOCK, "qty": 10,
                          "date": "2024-11-25", "date_settle": "2024-11-25",
                          "cost": 1300.0, "gain": -400.0, "denied": 0.0}, **changes),
                    {"account": "qb", "symbol": STOCK, "qty": 10,
                     "date": "2024-12-10", "date_settle": "2024-12-10",
                     "cost": 800.0, "gain": 50.0, "denied": 0.0}]
                prior, said = self.run_book(books, 2024, dispositions)
                self.assertEqual(sorted((g["account"], g["gain"], g["disallowed_amount"])
                                        for g in prior["transactions"]), expected)
                current, current_said = self.run_book(books, 2025, dispositions)
                self.assertEqual(current["transactions"], [])
                for text in (said, current_said):
                    self.assertIn("Form 1040-X", text)
                    if changes.get("qty") == "ten":
                        self.assertEqual(text.count(
                            "units or a cost that is not a number: not read"), 1)
                comparison = next(c for c in prior["prior_year_wash_review"]
                                  if c["account"] == "qc")
                self.assertEqual(comparison["corrected_totals"]["disallowed_amount"], 400.0)
                if changes:
                    self.assertIsNone(comparison["filed_totals"]["disallowed_amount"])
                else:
                    self.assertEqual(comparison["difference"]["disallowed_amount"], 400.0)


def _cli(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(SRC), TAXJSON_OFFLINE="1",
               TAXJSON_WIDTH="0")
    return subprocess.run(
        python_module_argv("taxjson.bin.taxjson_run",
                           ["-C", str(root), *args]),
        capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
        timeout=600)


@rule(R.US_RPT_13)
class TestUSYearEndCLI(unittest.TestCase):
    """The audit's reproduction (TJ-0339): `tjs run`, then
    `tjs edge-cases --json`, before and after a 2026 sale is added."""

    TT = ("BUYSELL 2025-11-03 10:00:00 ZZQ.US 10 USD 10 100 0\n"
          "BUYSELL 2025-11-17 10:00:00 ZZQ.US -10 USD 5 50 0\n"
          "BUYSELL 2025-11-20 10:00:00 ZZQ.US 10 USD 5 50 0\n")

    def test_a_next_year_sale_leaves_the_year_end(self):
        with tempfile.TemporaryDirectory(prefix="tj0284-") as td:
            root = Path(td)
            (root / "inputs" / "margin").mkdir(parents=True)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "usa"\n'
                'base_currency = "USD"\nsource_currencies = []\n\n'
                '[accounts.margin]\ntype = "taxable"\n')
            seen = []
            for later in ("", "BUYSELL 2026-02-10 10:00:00 ZZQ.US -10 USD "
                              "8 80 0\n"):
                (root / "inputs" / "margin" / "m.tt").write_text(
                    self.TT + later)
                r = _cli(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr)
                gains = json.loads((root / "work" / "margin_gains.json")
                                   .read_text(encoding="utf-8"))
                self.assertIn("inventory_year_end", gains)
                r = _cli(root, "edge-cases", "--json")
                self.assertEqual(r.returncode, 0, r.stderr)
                rows = json.loads(r.stdout)["year_boundary"][
                    "deferred_at_year_end"]
                seen.append(rows)
                r = _cli(root, "edge-cases", "--details")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(TITLE, r.stdout)
                self.assertIn("50.00 of denied losses sits in the cost of "
                              "the 10 units still held at the end of 2025",
                              " ".join(r.stdout.split()))
            (first, after) = seen
            self.assertEqual(first, after)
            self.assertEqual([(x["account"], x["symbol"], x["qty"],
                               x["deferred"], x["as_of"]) for x in first],
                             [("margin", "ZZQ.US", 10.0, 50.0,
                               "2025-12-31")])


if __name__ == "__main__":
    unittest.main()
