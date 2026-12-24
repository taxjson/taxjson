"""An RBC dividend booked at an assumed withholding rate is said, in the
year its income is counted in (backlog TJ-5548).

An RBC Direct dividend row marked NON-RES TAX WITHHELD carries only the
net: the parser books the gross as net / 0.85 and a TAX row of the
difference, the 15% US treaty rate whatever the payer's rate. A payer
taxed at another rate gave wrong foreign income and foreign tax with
nothing said: net 80 withheld at 20% (gross 100, tax 20) was booked as
gross 94.12 and tax 14.12. Now:

- the DIVIDEND and its TAX row carry `withholding_basis = "assumed"`; a
  row loader refuses another value (lib/assumed_withholding `is_assumed`,
  the one reader);
- the run says it once per account, beside the income-dating warnings
  and by the same rules (both engines): every marked payment whose income
  is of the tax year, a January payment counted in the year before (a
  listed RIC's dividend, a Canadian trust's distribution by its record
  date) included, one of another year never; nothing for an account
  taxjson.toml calls sheltered;
- its console line starts with the fact (`Assumed 15% withholding`, the
  account, the payments), at any width, the export's name only in the
  detail;
- it gives each payment's figures, where to compare them (the country's
  slip: `tjs slip-audit` compares a T5; Form 1099-DIV in the US) and
  the ticker.map line that books the payer's rate (`WITHHOLD ZZQX.US
  <rate>`, 15 confirming it: TJ-6176): no `.tt` lines to type, no row
  to delete.

All data synthetic: made-up tickers ZZQX, broker ids of 9s and 0s.
"""
import json
import tempfile
import unittest
from pathlib import Path

from _support.rbc_assumed_withholding import buy, build, div, export, tjs
from _support.rbc_rows import HDR, row
from taxjson.lib.brokerages.rbc_direct import RbcBrokerage


def _parse(body, *, taxable=True):
    """One export's rows as taxjson-brokerage parses it."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "rbc.csv"
        p.write_text(HDR + body, encoding="utf-8")
        ctx = RbcBrokerage.prepare_files([p])
        par = RbcBrokerage()
        par.account_context = ctx
        par.account_taxable = taxable
        par.country = "canada"
        return par.parse_file(p)


class TestTheRowsCarryTheAssumption(unittest.TestCase):

    def test_a_net_only_row_is_marked_on_both_records(self):
        rows = _parse(div("March 14, 2025", "80.00") + buy("January 10, 2025"))
        legs = [t for t in rows if t["action"] in ("DIVIDEND", "TAX")]
        self.assertEqual(sorted((t["action"], t.get("gross_amount"), t["net_amount"],
                                 t.get("withholding_basis")) for t in legs),
                         [("DIVIDEND", 94.12, 80.0, "assumed"),
                          ("TAX", None, 14.12, "assumed")])

    def test_a_dividend_with_its_gross_is_not_marked(self):
        plain = row("March 14, 2025", "Dividends", "ZZQX", "ZZQX HOLDINGS PLC", "0", "",
                    "100.00", "USD", "ZZQX HOLDINGS PLC CASH DIV ON 100 SHS")
        rows = _parse(plain + buy("January 10, 2025"))
        self.assertEqual([t.get("withholding_basis") for t in rows
                          if t["action"] in ("DIVIDEND", "TAX")], [None])


class TestOneReaderOfTheWord(unittest.TestCase):

    def _row(self, basis):
        from taxjson.lib.tx_load import coerce_transaction_row
        return coerce_transaction_row(
            {"action": "TAX", "date": "2025-03-14", "symbol": "ZZQX.US",
             "currency": "USD", "net_amount": 14.12, "type": "tax",
             "withholding_basis": basis}, 0, "book.json")

    def test_assumed_is_kept_and_none_is_none(self):
        self.assertEqual(self._row("assumed").to_dict()["withholding_basis"], "assumed")
        for none in ("", None):
            self.assertNotIn("withholding_basis", self._row(none).to_dict())

    def test_another_word_is_refused_by_the_loader_and_the_helper(self):
        from taxjson.lib.assumed_withholding import is_assumed
        with self.assertRaises(ValueError) as cm:
            self._row("guessed")
        self.assertIn("withholding_basis='guessed' is not 'assumed'", str(cm.exception))
        with self.assertRaises(ValueError):
            is_assumed({"withholding_basis": "Assumed"}, "x.json")
        self.assertFalse(is_assumed({}))
        self.assertTrue(is_assumed({"withholding_basis": "assumed"}))


def _said(out, err):
    """The run's console lines that say the assumption."""
    return [ln for ln in (out + err).splitlines() if "ssumed 15% withholding" in ln]


class TestTheYearTheIncomeIsCountedIn(unittest.TestCase):
    """The January cases: a payment paid in January and
    counted the year before is said in that year's run, not the next."""

    def _run(self, tmp, name, rows, *, country, year, settings=""):
        root = build(tmp, name, {"margin/rbc.csv": export(*rows)}, country=country,
                     year=year, settings=settings)
        return root, tjs(root, "run", "--details")

    def test_a_listed_ric_january_dividend_us(self):
        ric = 'ric_january_dividends = ["ZZQX.US"]\n'
        with tempfile.TemporaryDirectory() as tmp:
            root, (_rc, out, err) = self._run(
                tmp, "y2024", [div("January 6, 2025", "80.00"), buy()],
                country="usa", year=2024, settings=ric)
            self.assertEqual(len(_said(out, err)), 1, out + err)
            self.assertIn("assumed 15% withholding: margin: 1 dividend (ZZQX.US 2025-01-06)",
                          _said(out, err)[0])
            text = (root / "reports" / "margin.sum").read_text()
            self.assertIn("  2025-01-06 ZZQX.US (rbc.csv, income of 2024): net 80.00, "
                          "gross 94.12, foreign tax 14.12 USD", text)
            doc = json.loads(tjs(root, "sum", "--json")[1])
            self.assertTrue(doc["readiness"]["complete"])
            self.assertEqual([a["kind"] for a in doc["readiness"]["advisories"]],
                             ["assumed-withholding"])
            root, (_rc, out, err) = self._run(
                tmp, "y2025", [div("January 6, 2025", "80.00"), buy()],
                country="usa", year=2025, settings=ric)
            self.assertEqual(_said(out, err), [])
            self.assertNotIn("advisories", json.loads(tjs(root, "sum", "--json")[1])["readiness"])

    def test_a_canadian_trust_distribution_by_its_record_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, (_rc, out, err) = self._run(
                tmp, "ca", [div("January 6, 2025", "80.00", cur="CAD",
                                activity="Distribution", words="REC 12/30/24 DIST"),
                            buy(cur="CAD")], country="canada", year=2024)
            self.assertIn("margin: 1 dividend (ZZQX.TO 2025-01-06)", "".join(_said(out, err)))
            doc = json.loads(tjs(root, "slip-audit", "--json", check=False)[1])
            self.assertEqual([(e["date"], e["income_date"], e["tax"])
                              for e in doc["assumed_withholding"]],
                             [("2025-01-06", "2024-12-30", 14.12)])

    def test_march_and_january_both_counted_in_2024(self):
        ric = 'ric_january_dividends = ["ZZQX.US"]\n'
        with tempfile.TemporaryDirectory() as tmp:
            _root, (_rc, out, err) = self._run(
                tmp, "mix", [div("January 6, 2025", "80.00"),
                             div("March 14, 2024", "80.00"), buy()],
                country="usa", year=2024, settings=ric)
            self.assertIn("margin: 2 dividends (ZZQX.US 2024-03-14, ZZQX.US 2025-01-06)",
                          "".join(_said(out, err)))

    def test_a_payment_of_another_year_is_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            for country in ("canada", "usa"):
                _root, (_rc, out, err) = self._run(
                    tmp, country, [div("March 14, 2024", "80.00"),
                                   buy("January 10, 2023")], country=country, year=2025)
                self.assertEqual(_said(out, err), [], country)

    def test_a_sheltered_account_is_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "tfsa", {"margin/rbc.csv": export(
                div("March 14, 2024", "80.00"), buy())})
            toml = (root / "taxjson.toml").read_text()
            (root / "taxjson.toml").write_text(toml.replace('type = "taxable"', 'type = "sheltered"'))
            _rc, out, err = tjs(root, "run", "--details")
            self.assertEqual(_said(out, err), [])


class TestWhatTheRunSays(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        long = ("RBC_Direct_Investing_Activity_History_Individual_Account_From_"
                "January_to_December_Tax_Year_2024.csv")
        rows = export(div("March 14, 2024", "80.00"), buy())
        cls.ca = build(cls._tmp.name, "ca", {f"margin/{long}": rows})
        cls.us = build(cls._tmp.name, "us", {"margin/rbc.csv": rows}, country="usa")
        cls.ca_run = tjs(cls.ca, "run", width=120)
        cls.us_run = tjs(cls.us, "run", "--details")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_console_line_keeps_the_fact_at_any_width(self):
        line = _said(*self.ca_run[1:])
        self.assertEqual(line, ["Warning: Assumed 15% withholding: margin: 1 dividend "
                                "(ZZQX.US 2024-03-14) — `tjs run --details`"])
        _rc, out, err = tjs(self.ca, "run", width=40)
        self.assertIn("Warning: Assumed 15% withholding", "\n".join(_said(out, err)))

    def test_the_figures_where_to_compare_and_no_repair(self):
        text = (self.ca / "reports" / "margin.sum").read_text()
        at = text.index("ATTENTION: assumed 15% withholding")
        said = text[at:at + 900]
        self.assertIn("2024-03-14 ZZQX.US (RBC_Direct_Investing", said)
        # In the base currency, as booked (`tjs slip-audit` gives the USD).
        self.assertIn("paid in USD): net 108.00, gross 127.06, foreign tax 19.06 CAD", said)
        self.assertIn("Only a statement that gives each payment's gross and tax confirms the "
                      "rate; `tjs slip-audit` checks the year's totals against the T5 or T3, in "
                      "the boxes the books use (`--details` names them). `WITHHOLD ZZQX.US "
                      "<rate>` in ticker.map gives the payer's rate (15 confirms it).",
                      " ".join(said.split()))
        self.assertNotIn("boxes 15 and 16", said)
        for repair in ("DIVIDEND 2024", "TAX 2024", "delete", ".tt", "NR4"):
            self.assertNotIn(repair, said)

    def test_the_us_engine_names_its_forms(self):
        _rc, out, err = self.us_run
        said = out + err
        self.assertIn("assumed 15% withholding: margin: 1 dividend (ZZQX.US 2024-03-14)", said)
        self.assertIn("net 80.00, gross 94.12, foreign tax 14.12 USD", said)
        self.assertIn("compare the year's totals with Form 1099-DIV (boxes 1a and 7; a payment "
                      "in lieu, Form 1099-MISC box 8) or Form 1042-S.", " ".join(said.split()))
        at = said.index("assumed 15% withholding: margin")
        self.assertNotIn("T5", said[at:at + 600])
        self.assertNotIn("slip-audit", said[at:at + 600])


if __name__ == "__main__":
    unittest.main()
