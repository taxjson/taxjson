"""The planning views read a payment whose gross and tax RBC's export left
out (NON-RES TAX WITHHELD: inferred from the net at an assumed 15%) as
inferred, never as observed history (backlog TJ-6179), and the estimate
reads a TAX row in the year the books count it in (TJ-6182).

- `tjs div-estimate`: the history's inferred payments are listed apart
  from the frequency assumption (`assumed_withholding`, their pay dates)
  and the rate read from them is the assumed one, said
  (`withholding_rate_assumed`; 0.15, not the 14.12 / 94.12 the parser cut
  the net into); a payer whose tax the export gives reads neither.
- `tjs plot-tax`: each month's row lists its inferred income, and the
  default view names the months.
- `tjs amt`: the document carries the estimate's word on the foreign
  dividends and tax it reads.
- A trust's distribution of a December 30, 2024 record date paid
  January 6, 2025: the run counts its income and its TAX row in 2024;
  the 2024 estimate reads the TAX row too, the 2025 estimate none of it
  (it read 14.12 withheld and over its cap in 2025 before), in the text
  view as in `--json`.

All data synthetic: the made-up ticker ZZQX, broker ids of 9s and 0s.
"""
import json
import re
import tempfile
import unittest

from _support.rbc_assumed_withholding import buy, build, div, export, plain, taxrow, tjs

QUARTERS = ("March 14, 2024", "June 14, 2024", "September 16, 2024")


class TestPlanningViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        projects = {
            "net": (buy(), *(div(d, "80.00") for d in QUARTERS)),
            "paid": (buy(), *(r for d in QUARTERS
                              for r in (plain(d, "200.00"), taxrow(d, "-25.00")))),
            "one": (buy(), div("March 14, 2024", "80.00")),
            # A payment reversed and paid again at the payer's stated rate.
            "mixed": (buy(), div("May 20, 2024", "80.00"), div("June 10, 2024", "-80.00"),
                      div("June 10, 2024", "85.00")),
            # A day's payment with an inferred row and a row of its gross.
            "mixday": (buy(), div("March 14, 2024", "80.00"), plain("March 14, 2024", "40.00")),
        }
        for name, rows in projects.items():
            root = build(cls._tmp.name, name, {"margin/rbc.csv": export(*rows)})
            if name == "mixed":
                (root / "ticker.map").write_text("WITHHOLD ZZQX.US 20 since=2024-06-01\n")
            tjs(root, "run")
            setattr(cls, name, root)

    def _row(self, root):
        doc = json.loads(tjs(root, "div-estimate", "--date", "2024-09-18", "--json")[1])
        (r,) = doc["rows"]
        return (r["withholding_rate"], r["withholding_rate_assumed"], r["assumed_withholding"],
                r["frequency_assumed"])

    def test_the_projection_marks_its_inferred_history_and_rate(self):
        self.assertEqual(self._row(self.net),
                         (0.15, True, ["2024-03-14", "2024-06-14", "2024-09-16"], False))
        self.assertEqual(self._row(self.paid), (0.125, False, [], False))

    def test_a_reversal_and_its_payment_leave_the_history(self):
        # The one matcher leaves out the reversal and the payment it
        # reverses: the payment left is the stated one, at 20%, its own
        # 1.0625 a share (the day's two legs netted to 0.1213 before).
        doc = json.loads(tjs(self.mixed, "div-estimate", "--date", "2024-09-18", "--json")[1])
        (r,) = doc["rows"]
        self.assertEqual((r["withholding_rate"], r["withholding_rate_assumed"],
                          r["assumed_withholding"], r["payments"], r["last_per_share"]),
                         (0.2, False, [], 1, 1.0625))

    def test_a_day_with_one_inferred_row_is_marked(self):
        # 94.12 of its 134.12 and all of its tax inferred: marked, the
        # assumed rate projected (it read 0.105279, stated, and said nothing).
        doc = json.loads(tjs(self.mixday, "div-estimate", "--date", "2024-07-01", "--json")[1])
        (r,) = doc["rows"]
        self.assertEqual((r["withholding_rate"], r["withholding_rate_assumed"],
                          r["assumed_withholding"]), (0.15, True, ["2024-03-14"]))

    def test_the_projection_says_it(self):
        # A count under 100 columns, unwrapped at 120; --details names each.
        said = ("! 1 payer(s) projected from payments at an assumed 15% withholding — tjs "
                "div-estimate --details\n")
        for width in (0, 120):
            out = tjs(self.net, "div-estimate", "--date", "2024-09-18", width=width)[1]
            self.assertIn(said, out)
            self.assertEqual([ln for ln in out.splitlines() if ln.startswith("! ")
                              and len(ln) >= 100], [])
        details = tjs(self.net, "div-estimate", "--date", "2024-09-18", "--details", width=0)[1]
        self.assertIn("withholding 15.0% (the latest payment in margin, its gross and tax inferred "
                      "at that assumed rate); 3 of its payments (2024-03-14, 2024-06-14, "
                      "2024-09-16) give only the net", details)
        paid = tjs(self.paid, "div-estimate", "--date", "2024-09-18", "--details", width=0)[1]
        self.assertNotIn("inferred", paid)

    def test_the_monthly_slices_list_their_inferred_income(self):
        doc = json.loads(tjs(self.one, "plot-tax", "--province", "ON", "--other-income", "50000",
                             "--json")[1])
        self.assertEqual({r["month"]: r["assumed_withholding"] for r in doc["rows"]
                          if r["assumed_withholding"]},
                         {"2024-03": [{"account": "margin", "action": "DIVIDEND",
                                       "date": "2024-03-14", "income": 127.06,
                                       "symbol": "ZZQX.US"}]})
        out = tjs(self.one, "plot-tax", "--province", "ON", "--other-income", "50000", width=0)[1]
        self.assertIn("! 1 dividend at an assumed 15% withholding in Mar — tjs run --details\n", out)
        paid = tjs(self.paid, "plot-tax", "--province", "ON", "--json")[1]
        self.assertEqual([r["assumed_withholding"] for r in json.loads(paid)["rows"]
                          if r["assumed_withholding"]], [])

    def test_the_amt_document_carries_the_word(self):
        doc = json.loads(tjs(self.one, "amt", "--province", "ON", "--json")[1])
        self.assertEqual(doc["assumed_withholding"],
                         ["margin: 1 dividend (ZZQX.US 2024-03-14) at an assumed 15% withholding: "
                          "gross and tax inferred"])
        out = tjs(self.one, "amt", "--province", "ON", width=0)[1]
        self.assertIn("! some foreign dividends and tax above inferred at an assumed 15% "
                      "withholding — tjs run --details\n", out)
        # --details: each account's line after it, flush left.
        details = tjs(self.one, "amt", "--province", "ON", "--details", width=0)[1]
        self.assertIn("\nmargin: 1 dividend (ZZQX.US 2024-03-14) at an assumed 15% withholding: "
                      "gross and tax inferred\n", details)
        paid = json.loads(tjs(self.paid, "amt", "--province", "ON", "--json")[1])
        self.assertEqual(paid["assumed_withholding"], [])


class TestATaxRowInItsIncomesYear(unittest.TestCase):
    def test_the_estimate_reads_it_in_the_year_of_its_income(self):
        trust = div("January 6, 2025", "80.00", cur="CAD", activity="Distribution",
                    words="REC 12/30/24 DIST ON 100 SHS")
        got = {}
        with tempfile.TemporaryDirectory() as tmp:
            for year in (2024, 2025):
                root = build(tmp, f"y{year}", {"margin/rbc.csv": export(trust, buy(cur="CAD"))},
                             year=year)
                tjs(root, "run")
                for view in (("estimate", "--province", "ON"),
                             ("sum", "--province", "ON", "--other-income", "0")):
                    e = json.loads(tjs(root, *view, "--json")[1])["estimate"]
                    # The text view's own reading: the FTC from the TAX rows
                    # or, with none in the year, the assumed 15%.
                    ftc = re.search(r"Foreign dividends .*\[FTC [0-9.]+, (.+)\]",
                                    tjs(root, *view)[1])
                    got[(year, view[0])] = (e["foreign_withholding_unpaired"]["withheld"],
                                            e["foreign_withholding_over_cap"],
                                            e["foreign_withholding_inferred"],
                                            ftc and ftc.group(1))
        rows, none = (14.12, 14.12, True, "from the TAX rows"), (0.0, 0.0, False, "assumed 15%")
        self.assertEqual(got, {(2024, "estimate"): rows, (2024, "sum"): rows,
                               (2025, "estimate"): none, (2025, "sum"): none})

    def test_plot_tax_names_the_line_that_holds_it(self):
        # The month table counts the distribution, paid in January, in no
        # month of 2024: the YEAR line holds its income, and the mark is
        # there, never on December's 0.00 (TJ-6179's review).
        trust = div("January 6, 2025", "80.00", cur="CAD", activity="Distribution",
                    words="REC 12/30/24 DIST ON 100 SHS")
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "y", {"margin/rbc.csv": export(trust, buy(cur="CAD"))})
            tjs(root, "run")
            view = ("plot-tax", "--province", "ON", "--other-income", "50000")
            doc = json.loads(tjs(root, *view, "--json")[1])
            out = tjs(root, *view, width=0)[1]
        self.assertEqual(([r["month"] for r in doc["rows"] if r["assumed_withholding"]],
                          doc["year_assumed_withholding"]),
                         ([], [{"account": "margin", "action": "DIVIDEND", "date": "2024-12-30",
                                "income": 94.12, "symbol": "ZZQX.TO"}]))
        self.assertIn("! 1 dividend at an assumed 15% withholding in the YEAR line — tjs run "
                      "--details\n", out)


class TestTheLineNamesTwoPlaces(unittest.TestCase):
    def test_plot_tax_caps_the_months(self):
        # A payment in every month: two named and "+N more", under 100
        # columns (it named all twelve, up to 150).
        from taxjson.lib import tax_plot as TP
        months = TP.months_of_year(2024)
        entry = {"account": "margin", "action": "DIVIDEND", "income": 1.0, "symbol": "ZZQX.US"}
        doc = TP.build([{"month": m, "cum_tax": 0.0, "cum_income": 0.0} for m in months],
                       year=2024, base="CAD", year_estimate=0.0, year_income=0.0,
                       label="canada/ON", accounts=["margin"],
                       assumed_withholding=[(m, dict(entry, date=m + "-15")) for m in months])
        acts = [ln for ln in TP.render(doc).text().splitlines() if ln.startswith("! ")]
        self.assertIn("! 12 dividends at an assumed 15% withholding in Jan, Feb +10 more — tjs run "
                      "--details", acts)
        self.assertEqual([ln for ln in acts if len(ln) >= 100], [])


if __name__ == "__main__":
    unittest.main()
