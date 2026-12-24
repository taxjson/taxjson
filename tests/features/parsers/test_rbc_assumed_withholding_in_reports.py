"""Every report that shows a dividend booked at an assumed withholding
rate says so, and every reader of the word checks it (backlog TJ-5548).

An RBC dividend row that gives only its net is booked at gross = net /
0.85, tax the difference, both rows marked `withholding_basis =
"assumed"` (test_rbc_assumed_withholding_is_said). The figure reaches
the income reports, the estimate, the T1135, the year's lock and the
slip audit; each said nothing of the assumption. Now:

- `tjs sum` one `! ` line; its `--json` readiness an `advisories` entry
  (kind `assumed-withholding`) that leaves `complete` as it is;
- `tjs estimate` never calls the tax actual: `foreign_tax_rows_inferred`
  and the FTC's source name the inferred part;
- `tjs divs`, `tjs events`, `tjs divs-sum` and `tjs dil-sum` one warning
  (`--json`: the rows' `withholding_basis`, the sums' `assumed_withholding`);
- `tjs t1135` one line, a property's `assumed_withholding` in `--json`;
- `tjs close-year` says it after Income and the lock records the
  payments (`assumed_withholding`);
- dedup keeps the mark whichever copy survives; the conversion to `.tt`
  writes it on the lines (`withholding=assumed_15%`, TJ-6177); another
  value is refused by every view;
- `tjs slip-audit` lists each payment with its own net, gross and tax
  (never a day's), at the rule's 15%, every account's (a slip or none),
  in one line by default (the list behind `--details`), naming each
  payment's account and export.

All data synthetic: made-up ticker ZZQX, broker ids of 9s and 0s.
"""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _support.rbc_assumed_withholding import (BROKER_IDS, buy, build, div, export, slips,
                                              t5, tjs)
from taxjson.lib import out

_ACT = "1 dividend at an assumed 15% withholding: gross and tax inferred"


class TestTheIncomeReportsSayIt(unittest.TestCase):
    """One Canadian project: 80 USD net, the T5 at the payer's 20%."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = build(cls._tmp.name, "ca", {
            "margin/rbc.csv": export(div("March 14, 2024", "80.00"), buy()),
            "slips/slips.toml": slips(t5())})
        tjs(cls.root, "run")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_sum_says_it_once_and_its_readiness_qualifies(self):
        _rc, text, err = tjs(self.root, "sum")
        self.assertEqual([ln for ln in (text + err).splitlines() if "15%" in ln],
                         [f"! {_ACT} — tjs run --details"])
        ready = json.loads(tjs(self.root, "sum", "--json")[1])["readiness"]
        self.assertTrue(ready["complete"])
        self.assertEqual(ready["issues"], [])
        self.assertEqual([a["kind"] for a in ready["advisories"]], ["assumed-withholding"])
        self.assertIn("margin: 1 dividend (ZZQX.US 2024-03-14)", ready["advisories"][0]["detail"])

    def test_the_estimate_never_calls_the_tax_actual(self):
        est = json.loads(tjs(self.root, "estimate", "--province", "ON", "--json")[1])["estimate"]
        self.assertEqual((est["ftc_basis"], est["foreign_tax_from_rows"],
                          est["foreign_tax_rows_inferred"], est["foreign_tax_by_assumption"]),
                         ("tax_rows", 19.06, True, 0.0))
        self.assertNotIn("actual", est["ftc_source"])
        self.assertIn("some of the tax counted is in TAX rows inferred at an assumed 15% "
                      "withholding", est["ftc_source"])
        _rc, text, _err = tjs(self.root, "estimate", "--province", "ON")
        self.assertIn("[FTC 0.00 of 19.06, from the TAX rows, some inferred at 15%]", text)

    def test_divs_and_events_say_it_and_name_the_line(self):
        # (events shows the TAX row too)
        for view, said in (("divs", "1 row"), ("events", "2 rows")):
            _rc, _text, err = tjs(self.root, view)
            self.assertIn(f"Warning: {said} at an assumed 15% withholding: gross and "
                          "tax inferred", err, view)
            self.assertIn("DIVIDEND ZZQX.US 2024-03-14", err, view)
            self.assertIn("`WITHHOLD ZZQX.US <rate>` in ticker.map gives the payer's rate "
                          "(15 confirms it).", " ".join(err.split()), view)
        doc = json.loads(tjs(self.root, "divs", "--json")[1])
        self.assertEqual([r.get("withholding_basis") for r in doc["rows"]], ["assumed"])

    def test_divs_sum_names_the_payments(self):
        _rc, _text, err = tjs(self.root, "divs-sum")
        self.assertIn(f"Warning: {_ACT}", err)
        doc = json.loads(tjs(self.root, "divs-sum", "--json")[1])
        self.assertEqual(doc["assumed_withholding"], [
            {"account": "margin", "symbol": "ZZQX.US", "date": "2024-03-14",
             "income_date": "2024-03-14", "tax_date": "2024-03-14", "currency": "USD",
             "net": 80.0, "gross": 94.12, "tax": 14.12, "rate": 0.15, "source": "rbc.csv"}])

    def test_the_t1135_income(self):
        _rc, text, _err = tjs(self.root, "t1135")
        self.assertIn("! INCOME of ZZQX.US: a dividend's gross inferred at an assumed 15% "
                      "withholding — tjs t1135 --details", text)
        doc = json.loads(tjs(self.root, "t1135", "--json")[1])
        self.assertEqual([(p["symbol"], p["income"], p["assumed_withholding"])
                          for p in doc["properties"]], [("ZZQX.US", 127.06, True)])


class TestAPaymentInLieu(unittest.TestCase):

    def test_dil_sum_names_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "pil", {"margin/rbc.csv": export(
                div("March 14, 2024", "80.00", words="PAYMENT IN LIEU OF DIVIDEND"), buy())})
            tjs(root, "run")
            _rc, _text, err = tjs(root, "dil-sum")
            self.assertIn("Warning: 1 payment in lieu at an assumed 15% withholding: gross and "
                          "tax inferred", err)
            doc = json.loads(tjs(root, "dil-sum", "--json")[1])
            self.assertEqual([(e["symbol"], e["gross"], e["tax"]) for e in
                              doc["assumed_withholding"]], [("ZZQX.US", 94.12, 14.12)])


class TestTheLockRecordsIt(unittest.TestCase):

    def test_close_year_us(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "us", {"margin/rbc.csv": export(
                div("March 14, 2024", "80.00"), buy())}, country="usa")
            tjs(root, "run")
            _rc, text, _err = tjs(root, "close-year", "--yes")
            self.assertIn(f"Income:              94.12  of it, {_ACT}", text)
            lock = json.loads((root / "filed" / "2024.json").read_text())
            self.assertEqual(lock["assumed_withholding"], [
                {"account": "margin", "symbol": "ZZQX.US", "date": "2024-03-14",
                 "action": "DIVIDEND", "income": 94.12}])


def _book_rows(marked, source):
    """The two legs of one RBC payment as a JSON book holds them."""
    from taxjson.lib.tx_load import coerce_transaction_row
    legs = [{"action": "DIVIDEND", "date": "2024-03-14", "symbol": "ZZQX.US",
             "currency": "USD", "gross_amount": 94.12, "net_amount": 80.0,
             "quantity": 100.0, "type": "dividend"},
            {"action": "TAX", "date": "2024-03-14", "symbol": "ZZQX.US",
             "currency": "USD", "net_amount": 14.12, "type": "tax"}]
    out_ = []
    for i, t in enumerate(legs):
        t = dict(t, account="margin", source=source, broker="rbc_direct")
        if marked:
            t["withholding_basis"] = "assumed"
        out_.append(coerce_transaction_row(t, i, source))
    return out_


class TestDedupKeepsTheMark(unittest.TestCase):

    def test_whichever_copy_survives(self):
        from taxjson.bin.taxjson_sort import deduplicate
        for plain in ("aaa.csv", "zzz.csv"):
            rows = _book_rows(False, plain) + _book_rows(True, "rbc.csv")
            kept = deduplicate(rows)
            self.assertEqual(sorted((t.action, t.withholding_basis) for t in kept),
                             [("DIVIDEND", "assumed"), ("TAX", "assumed")], plain)


class TestTheWordIsCheckedAndKept(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = build(cls._tmp.name, "ca", {
            "margin/rbc.csv": export(div("March 14, 2024", "80.00"), buy()),
            "slips/slips.toml": slips(t5())})
        tjs(cls.root, "run")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_conversion_keeps_the_mark(self):
        from taxjson.lib.tt_format import json_to_tt_lines
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            lines = list(json_to_tt_lines(self.root / "work" / "margin_rbc_direct.json"))
        marked = [ln.split()[0] for ln in lines if ln.endswith(" withholding=assumed_15%")]
        self.assertEqual(sorted(marked), ["DIVIDEND", "TAX"], lines)
        self.assertNotIn("withholding", err.getvalue())

    def test_another_word_stops_every_view(self):
        root = Path(self._tmp.name) / "edited"
        shutil.copytree(self.root, root)
        for p in (root / "work").glob("*.json"):
            text = p.read_text()
            p.write_text(text.replace('"withholding_basis": "assumed"',
                                      '"withholding_basis": "guessed"'))
        for view in (("slip-audit", "--json"), ("divs", "--json"), ("divs-sum", "--json"),
                     ("events",)):
            rc, _text, err = tjs(root, *view, check=False)
            self.assertEqual(rc, 2, (view, err))
            self.assertIn("withholding_basis='guessed' is not 'assumed'", err, view)


def _audit(root, *args):
    rc, text, err = tjs(root, "slip-audit", *args, check=False)
    return rc, text, err


class TestTheSlipAuditPerPayment(unittest.TestCase):

    def test_two_payments_of_a_day_each_its_own_tax(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {
                "margin/rbc.csv": export(div("March 14, 2024", "40.00"),
                                         div("March 14, 2024", "80.00"), buy()),
                "slips/slips.toml": slips(t5(gross="141.18", tax="21.18"))})
            tjs(root, "run")
            doc = json.loads(_audit(root, "--json")[1])
            self.assertEqual(sorted((e["net"], e["gross"], e["tax"], e["rate"])
                                    for e in doc["assumed_withholding"]),
                             [(40.0, 47.06, 7.06, 0.15), (80.0, 94.12, 14.12, 0.15)])

    def test_the_rate_is_the_rule_s_and_the_line_fits(self):
        days = [div(f"March {d}, 2024", f"0.{d:02d}") for d in range(1, 17)]
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {
                "margin/rbc.csv": export(*days, buy()),
                "slips/slips.toml": slips(t5(gross="1.60", tax="0.24"))})
            tjs(root, "run")
            doc = json.loads(_audit(root, "--json")[1])
            self.assertEqual({e["rate"] for e in doc["assumed_withholding"]}, {0.15})
            self.assertEqual(len(doc["assumed_withholding"]), 16)
            _rc, text, _err = _audit(root)
            said = [ln for ln in text.splitlines() if "assumed" in ln]
            self.assertEqual(len(said), 1, text)
            self.assertTrue(said[0].startswith("! 16 dividends at an assumed 15% withholding"),
                            said)
            self.assertLessEqual(len(said[0]), 100)
            self.assertEqual(out.lint(text, 120, allow=("tjs ",)), [])
            for wrong in ("17%", "25%", "0%-", "None"):
                self.assertNotIn(wrong, text)

    def test_no_slip_both_views_say_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {"margin/rbc.csv": export(div("March 14, 2024", "80.00"),
                                                             buy())})
            tjs(root, "run")
            rc, text, _err = _audit(root)
            self.assertEqual(rc, 1)
            self.assertIn("! 1 dividend at an assumed 15% withholding (margin ZZQX.US 2024-03-14)"
                          " — tjs slip-audit --details", text)
            _rc, text, _err = _audit(root, "--details")
            self.assertIn("ASSUMED WITHHOLDING", text)
            self.assertIn("- margin ZZQX.US 2024-03-14 (rbc.csv): net 80.00, gross 94.12, "
                          "foreign tax 14.12 USD", text)
            self.assertNotIn("NR4", text)
            flat = " ".join(text.split())
            self.assertIn("so agreement cannot confirm any one payment's rate: a statement that "
                          "gives each payment's gross and tax does.", flat)
            self.assertIn("foreign tax 14.12 USD; in foreign income (T5 15, T3 24/25), its tax "
                          "in foreign tax withheld (T5 16, T3 33/34)", flat)
            self.assertNotIn("Where the T5's boxes 15 and 16 differ", flat)

    def test_five_accounts_one_line(self):
        names = ("margin", "part2", "part3", "part4", "part5")
        files = {f"{a}/rbc.csv": export(div("March 14, 2024", "80.00", acct=b),
                                        buy(acct=b))
                 for a, b in zip(names, BROKER_IDS)}
        files["slips/slips.toml"] = slips(*(t5(account=a) for a in names))
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", files, accounts=names)
            tjs(root, "run")
            _rc, text, _err = _audit(root)
            self.assertEqual(len([ln for ln in text.splitlines() if "assumed" in ln]), 1, text)
            self.assertLessEqual(len(out.prose_lines(text)), 6, text)
            _rc, text, _err = _audit(root, "--details")
            for a in names:
                self.assertIn(f"- {a} ZZQX.US 2024-03-14 (rbc.csv): net 80.00", text)

    def test_a_combined_account_names_each_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {
                "margin/rbc.csv": export(div("March 14, 2024", "80.00"), buy()),
                "margin/b.csv": export(div("March 14, 2024", "40.00", acct=BROKER_IDS[1]),
                                       buy(acct=BROKER_IDS[1])),
                "slips/slips.toml": slips(t5(broker=BROKER_IDS[0]),
                                          t5(gross="47.06", tax="7.06",
                                             broker=BROKER_IDS[1]))},
                account_lines="combined_broker_accounts = true\n")
            tjs(root, "run")
            _rc, text, _err = _audit(root, "--details")
            at = text.index("ASSUMED WITHHOLDING")
            self.assertIn("- margin ZZQX.US 2024-03-14 (b.csv): net 40.00, gross 47.06, "
                          "foreign tax 7.06 USD", text[at:])
            self.assertIn("- margin ZZQX.US 2024-03-14 (rbc.csv): net 80.00, gross 94.12, "
                          "foreign tax 14.12 USD", text[at:])


if __name__ == "__main__":
    unittest.main()
