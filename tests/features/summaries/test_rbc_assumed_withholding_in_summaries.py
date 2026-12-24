"""The summaries that read a payment whose gross and tax RBC's export left
out (NON-RES TAX WITHHELD: inferred from the net at an assumed 15%) say
so, read through the one matcher of a reversal and its payment
(lib/assumed_withholding; backlog TJ-5548).

- `tjs t1135`: a payment and its reversal are no inferred income, as no
  other view lists them (TJ-6228); `--details` names every property
  whose income is inferred, the default view the first two (TJ-6181).
- A sheltered account's inferred dividends and payments in lieu, which
  the totals of all accounts add: `tjs sum`, `tjs divs-sum` and `tjs
  dil-sum` say them apart from the taxable ones
  (`assumed_withholding_sheltered`), the readiness untouched (TJ-6181).
- The stage summaries and the year's lock: the `.sum`'s gains table and
  INCOME SUMMARY end with the word, taxjson-sum-income and
  taxjson-sum-gains carry the entries in --json, the account's
  report.json in its gains part, and `tjs years --json` the lock's
  record beside its income (TJ-6180).

All data synthetic: made-up tickers ZZQX to ZZQZ and ZZQA, broker ids of
9s and 0s.
"""
import json
import tempfile
import unittest
from pathlib import Path

from _support.rbc_assumed_withholding import (buy, build, div, export, plain, slips, t5, tjs,
                                              tool)

DAY = "March 14, 2024"
PIL = "PAYMENT IN LIEU OF DIVIDEND"
ENTRY = {"account": "margin", "action": "DIVIDEND", "date": "2024-03-14", "income": 127.06,
         "symbol": "ZZQX.US"}
SAID = ("Of these totals, 1 dividend (ZZQX.US 2024-03-14) at an assumed 15% withholding: gross "
        "and tax inferred (`tjs run --details` gives each one's figures).")


def _sheltered(root):
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text().replace('type = "taxable"', 'type = "sheltered"'))
    return root


class TestSummaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = cls._tmp.name
        four = [buy(sym=s) for s in ("ZZQX", "ZZQY", "ZZQZ", "ZZQA")] + [
            div(DAY, "80.00", sym="ZZQX"), div(DAY, "80.00", sym="ZZQY"),
            div(DAY, "40.00", sym="ZZQZ"), plain(DAY, "40.00", sym="ZZQA")]
        cls.reversed = build(tmp, "reversed", {"margin/rbc.csv": export(
            buy(), div("May 20, 2024", "80.00"), div("June 10, 2024", "-80.00"),
            div("June 10, 2024", "85.00"))})
        (cls.reversed / "ticker.map").write_text("WITHHOLD ZZQX.US 20 since=2024-06-01\n")
        cls.four = build(tmp, "four", {"margin/rbc.csv": export(*four)})
        cls.shel = _sheltered(build(tmp, "shel", {"margin/rbc.csv": export(*four)}))
        cls.pil = _sheltered(build(tmp, "pil", {"margin/rbc.csv": export(
            buy(), div(DAY, "80.00", words=PIL))}))
        # A trust's distribution of a December record date paid in January.
        cls.trust = build(tmp, "trust", {"margin/rbc.csv": export(
            div("January 6, 2025", "80.00", cur="CAD", activity="Distribution",
                words="REC 12/30/24 DIST ON 100 SHS"), buy(cur="CAD"))})
        cls.top = Path(tmp) / "years"
        cls.year = build(cls.top, "2024", {"margin/rbc.csv": export(div(DAY, "80.00"), buy()),
                                           "slips/slips.toml": slips(t5(gross="94.12",
                                                                        tax="14.12"))})
        for root in (cls.reversed, cls.four, cls.shel, cls.pil, cls.year, cls.trust):
            tjs(root, "run")

    def test_t1135_leaves_out_a_reversed_payment(self):
        doc = json.loads(tjs(self.reversed, "t1135", "--json")[1])
        self.assertEqual([(p["symbol"], p["assumed_withholding"]) for p in doc["properties"]],
                         [("ZZQX.US", False)])
        self.assertNotIn("INCOME of ZZQX.US", tjs(self.reversed, "t1135", width=0)[1])

    def test_t1135_details_name_every_property(self):
        details = tjs(self.four, "t1135", "--details", width=0)[1]
        self.assertIn("warning: INCOME of ZZQX.US, ZZQY.US, ZZQZ.US: a dividend's gross inferred "
                      "at an assumed 15% withholding\n", details)
        self.assertIn("! INCOME of ZZQX.US, ZZQY.US +1 more: a dividend's gross inferred at an "
                      "assumed 15% withholding — tjs t1135 --details\n",
                      tjs(self.four, "t1135", width=0)[1])

    def test_a_sheltered_accounts_inferred_income_is_said_apart(self):
        rc, out, err = tjs(self.shel, "sum", "--json")
        doc = json.loads(out)
        self.assertEqual([e["symbol"] for e in doc["assumed_withholding_sheltered"]],
                         ["ZZQX.US", "ZZQY.US", "ZZQZ.US"])
        self.assertEqual(doc["readiness"], {"complete": True, "issues": []})
        # One account's payments: "in a sheltered account"; the line under
        # 100 columns, its pointer the view that lists each account's.
        self.assertIn("tjs sum: warning: 3 dividends at an assumed 15% withholding in a sheltered "
                      "account\n", tjs(self.shel, "sum", width=0)[2])
        self.assertIn("! 3 dividends at an assumed 15% withholding in a sheltered account — tjs "
                      "sum --details\n", tjs(self.shel, "sum")[1])
        pil = [ln for ln in tjs(self.pil, "sum")[1].splitlines()
               if ln.startswith("! ") and "sheltered" in ln]
        self.assertEqual(pil, ["! 1 payment in lieu at an assumed 15% withholding in a sheltered "
                               "account — tjs sum --details"])
        self.assertLess(len(pil[0]), 100)
        divs = json.loads(tjs(self.shel, "divs-sum", "--json")[1])
        self.assertEqual((divs["assumed_withholding"],
                          [e["symbol"] for e in divs["assumed_withholding_sheltered"]]),
                         ([], ["ZZQX.US", "ZZQY.US", "ZZQZ.US"]))
        self.assertIn("ZZQX.US 2024-03-14 (margin), ZZQY.US 2024-03-14 (margin), ZZQZ.US "
                      "2024-03-14 (margin): in the total of all accounts, not the taxable one; "
                      "`tjs sum --details` lists each account's.",
                      tjs(self.shel, "divs-sum", width=0)[2])
        dil = json.loads(tjs(self.pil, "dil-sum", "--json")[1])
        self.assertEqual((dil["assumed_withholding"],
                          [(e["symbol"], e["gross"], e["tax"])
                           for e in dil["assumed_withholding_sheltered"]]),
                         ([], [("ZZQX.US", 94.12, 14.12)]))
        self.assertIn("tjs dil-sum: warning: 1 payment in lieu at an assumed 15% withholding in a "
                      "sheltered account", tjs(self.pil, "dil-sum", width=0)[2])

    def test_the_stage_summaries_say_it(self):
        text = (self.year / "reports" / "margin.sum").read_text()
        head, income = text.split("INCOME SUMMARY", 1)
        self.assertIn(SAID, head)
        self.assertIn(SAID, income)
        rc, out, err = tool("taxjson_sum_income", "work/margin_base.json", "--year", "2024",
                            "--gains", "work/margin_gains.json", "--json", cwd=self.year)
        self.assertEqual(rc, 0, err)
        self.assertEqual([(e["symbol"], e["net"], e["gross"], e["tax"])
                          for e in json.loads(out)["assumed_withholding"]],
                         [("ZZQX.US", 108.0, 127.06, 19.06)])
        rc, out, err = tool("taxjson_sum_gains", "work/margin_gains_wash.json", "--json",
                            cwd=self.year)
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["assumed_withholding"], [dict(ENTRY, account="")])
        report = json.loads((self.year / "work" / "margin_report.json").read_text())
        self.assertEqual(report["gains"]["assumed_withholding"], [ENTRY])

    def test_one_sum_names_a_payment_by_one_date(self):
        # The date the income rules count it on, under both tables, the
        # wash .sum's too (it named the pay date under the INCOME SUMMARY;
        # the run's diagnostic above them names the pay date and the year
        # it is income of).
        for name in ("margin.sum", "margin_wash.sum"):
            text = (self.trust / "reports" / name).read_text()
            self.assertEqual(text.count("Of these totals, 1 dividend (ZZQX.TO 2024-12-30) at an "
                                        "assumed 15%"), 2, name)
            self.assertNotIn("Of these totals, 1 dividend (ZZQX.TO 2025-01-06)", text)

    def test_the_years_view_carries_the_locks_record(self):
        tjs(self.year, "close-year", "--yes")
        doc = json.loads(tjs(self.top, "years", "--json")[1])
        self.assertEqual([(y["year"], y["totals"]["income"], y["totals"]["assumed_withholding"])
                          for y in doc["years"]], [(2024, 127.06, [ENTRY])])
        lock = self.year / "filed" / "2024.json"
        doc = json.loads(lock.read_text())
        # A lock closed before the record (every released one) cannot say:
        # null, never the [] of a year with none.
        lock.write_text(json.dumps({k: v for k, v in doc.items() if k != "assumed_withholding"}))
        got = json.loads(tjs(self.top, "years", "--json")[1])["years"][0]
        self.assertEqual((got["problem"], got["totals"]["assumed_withholding"]), (None, None))
        # A damaged record is the lock's damage, its reason said, as `tjs
        # check-filed` says it (it read "cannot be read", check-filed OK).
        bad = dict(doc, assumed_withholding=[dict(ENTRY, income="127.06")])
        lock.write_text(json.dumps(bad))
        got = json.loads(tjs(self.top, "years", "--json")[1])["years"][0]
        why = ("filed/2024.json: its assumed_withholding record's entry 0 (ZZQX.US) has no income "
               "of its kind (text; income a number)")
        self.assertEqual(got["problem"], why)
        rc, out, err = tjs(self.year, "check-filed", check=False, width=0)
        self.assertIn(why, out + err)
        lock.write_text(json.dumps(doc))

    def test_close_year_records_none_as_empty(self):
        # Every lock close-year writes records the list, [] for none (the
        # reversal and its payment are none).
        tjs(self.reversed, "close-year", "--yes")
        lock = json.loads((self.reversed / "filed" / "2024.json").read_text())
        self.assertEqual(lock["assumed_withholding"], [])


if __name__ == "__main__":
    unittest.main()
