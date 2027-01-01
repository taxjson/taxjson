"""The word on a dividend booked at an assumed withholding rate gives the
parser's own figures, in every window that shows one of its legs, read
from the books themselves; every reader refuses a mark it does not know
(backlog TJ-5548).

- Each payment's own net and tax: its two legs joined by the payment,
  never the day's TAX rows shared out across its dividends (three
  payments of one day, a partial reversal), nor across the currencies a
  day's payments of one listing were paid in. The run's warning gives
  the tax as booked (a net of 62.21: 14.82, as the income table).
- The estimate's `foreign_tax_rows_inferred` is a flag: whether the tax
  counted from the TAX rows draws on inferred ones (a payment in lieu
  alone, beside another security's paid tax, a reversal on another
  security, a cent counted from inferred rows alone, an inferred
  reversal netted against paid tax); `foreign_withholding_inferred` is
  the inferred part of what the rows withheld, said in a note.
- A TAX row kept in another year than its dividend's income (a trust's
  December record date beside a plain dividend paid the same January
  day) is said in that year's run, events, slip audit and estimate; one
  that moves with it is dated by its income in divs-sum as in the slip
  audit (a trust's record date, a listed RIC's January dividend).
- `tjs sum`'s advisory comes from the gains files (the run's log
  removed), the year's and the accounts asked for; its fix names the
  country's comparison (no slip audit in the US).
- The slip audit reads a payment's mark on either copy of its rows (an
  older native book without it).
- Another `withholding_basis` exits 2 at each reader: the book loader
  (div-estimate, taxjson-convert-tt), the estimate's dividend leg, the
  gains reader (taxjson-sum-gains), the FX-on-cash ledger and the sum
  and estimate that read it, close-year (no lock written) and
  taxjson-diff; missing, "" and null read as none.
- Two payments in lieu are said as such, the slip audit too;
  close-year says it once.

All data synthetic: made-up tickers ZZQX and ZZQY, broker ids of 9s and 0s.
"""
import json
import re
import shutil
import tempfile
import unittest

from _support.filing_run_record import left_by_the_run
from _support.rbc_assumed_withholding import (buy, build, div, export, plain, set_mark, slips,
                                              t5, taxrow, tjs, tool)

PIL = "PAYMENT IN LIEU OF DIVIDEND"


def _setup(cls, projects):
    """Build and run each of `projects` ({name: (rows, build kwargs)}) once
    for the class: cls.<name> is its root. A `files` kwarg adds files
    under inputs/."""
    cls._tmp = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls._tmp.cleanup)
    for name, (rows, kw) in projects.items():
        kw = dict(kw)
        files = {"margin/rbc.csv": export(*rows), **kw.pop("files", {})}
        root = build(cls._tmp.name, name, files, **kw)
        tjs(root, "run")
        setattr(cls, name, root)


def _payments(root, view):
    rc, out, err = tjs(root, view, "--json", check=False)
    assert rc in (0, 1), (view, rc, err)
    return [(e["net"], e["tax"]) for e in json.loads(out)["assumed_withholding"]]


def _said(root):
    """The run's per-payment lines (the account's .sum)."""
    text = (root / "reports" / "margin.sum").read_text()
    return text[text.index("ATTENTION: assumed 15% withholding"):][:1500]


def _estimate(root, *more):
    return json.loads(tjs(root, "estimate", "--province", "ON", "--json", *more)[1])["estimate"]


class TestEachPaymentsOwnFigures(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls, {
            "three": ([div("March 14, 2024", "80.00"), div("March 14, 2024", "10.00"),
                       div("March 14, 2024", "10.05"), buy()], {}),
            "rev": ([div("March 14, 2024", "80.00"), div("March 14, 2024", "-79.98"),
                     buy()], {}),
            "cents": ([div("March 14, 2024", "62.21"), buy()], {})})

    def test_three_payments_of_a_day(self):
        for view in ("divs-sum", "slip-audit"):
            got = _payments(self.three, view)
            self.assertEqual(got, [(10.0, 1.76), (10.05, 1.77), (80.0, 14.12)], view)
            # The TAX rows the parser booked: 14.12 + 1.76 + 1.77.
            self.assertAlmostEqual(sum(t for _n, t in got), 17.65, places=6)
        said = _said(self.three)
        for line in ("net 13.50, gross 15.88, foreign tax 2.38 CAD",
                     "net 13.57, gross 15.96, foreign tax 2.39 CAD",
                     "net 108.00, gross 127.06, foreign tax 19.06 CAD"):
            self.assertIn(line, said)

    def test_a_partial_reversal(self):
        for view in ("divs-sum", "slip-audit"):
            self.assertEqual(_payments(self.rev, view),
                             [(-79.98, -14.11), (80.0, 14.12)], view)
        said = _said(self.rev)
        self.assertIn("net -107.97, gross -127.02, foreign tax -19.05 CAD", said)
        self.assertIn("net 108.00, gross 127.06, foreign tax 19.06 CAD", said)

    def test_the_warning_gives_the_booked_tax(self):
        text = (self.cents / "reports" / "margin.sum").read_text()
        self.assertIn("net 83.98, gross 98.81, foreign tax 14.82 CAD", _said(self.cents))
        self.assertRegex(text, r"ZZQX\.US\s+98\.81\s+0\.00\s+14\.82\s+83\.98")
        self.assertNotIn("14.83", text)


class TestOneCurrencyADay(unittest.TestCase):
    """A day's payments of one listing paid in two currencies: converted
    at two rates, their legs pair within each currency."""

    @classmethod
    def setUpClass(cls):
        usd = div("March 14, 2024", "79.08")
        _setup(cls, {
            "pil": ([usd, div("March 14, 2024", "106.77", cur="CAD", words=PIL), buy()], {}),
            "two": ([usd, div("March 14, 2024", "106.77", cur="CAD"), buy()], {})})

    def _check(self, root):
        said = _said(root)
        self.assertIn("2024-03-14 ZZQX.US (rbc.csv, paid in USD): net 106.76, gross 125.60, "
                      "foreign tax 18.85 CAD", said)
        self.assertIn("2024-03-14 ZZQX.US (rbc.csv): net 106.77, gross 125.61, foreign tax "
                      "18.84 CAD", said)
        self.assertEqual(_payments(root, "slip-audit"), [(79.08, 13.96), (106.77, 18.84)])

    def test_a_dividend_and_a_payment_in_lieu(self):
        self._check(self.pil)

    def test_two_dividends(self):
        self._check(self.two)


class TestTheEstimateNeverOverstates(unittest.TestCase):
    """The inferred tax not counted, the tax counted another security's
    paid one, the tax counted an inferred one; a cent counted from
    inferred rows alone (each of two securities: 79.99 and a -79.98
    reversal), an inferred reversal netted against paid tax."""

    @classmethod
    def setUpClass(cls):
        pil = div("March 14, 2024", "80.00", words=PIL)
        cents = [div("March 14, 2024", "79.99", sym=s) for s in ("ZZQX", "ZZQY")] + [
            div("March 14, 2024", "-79.98", sym=s) for s in ("ZZQX", "ZZQY")]
        _setup(cls, {
            "alone": ([pil, buy()], {}),
            "beside": ([pil, buy(), buy(sym="ZZQY"), plain("May 16, 2024", "100.00", sym="ZZQY"),
                        taxrow("May 16, 2024", "-15.00", sym="ZZQY")], {}),
            "reversal": ([div("March 14, 2024", "80.00"), buy(), buy(sym="ZZQY"),
                          div("May 16, 2024", "-80.00", sym="ZZQY")], {}),
            "cents": (cents + [buy(), buy(sym="ZZQY")], {}),
            "signed": ([plain("March 14, 2024", "200.00"), taxrow("March 14, 2024", "-25.00"),
                        div("May 16, 2024", "-80.00"), buy()], {})})

    def _check(self, root, counted, flag, net="19.06"):
        est = _estimate(root)
        self.assertEqual((est["foreign_tax_from_rows"], est["foreign_tax_rows_inferred"],
                          est["foreign_withholding_inferred"]), (counted, flag, True))
        self.assertNotIn("actual", est["ftc_source"])
        self.assertIn(("some" if flag else "none") + " of the tax counted is in TAX rows "
                      "inferred at an assumed 15% withholding", est["ftc_source"])
        self.assertIn(f"Foreign tax inferred: of the tax the TAX rows withheld, a net {net} "
                      "is inferred from a dividend's net at an assumed 15% withholding",
                      " ".join(est["notes"]))

    def test_a_payment_in_lieu_alone(self):
        self._check(self.alone, 0.0, False)

    def test_beside_another_securitys_paid_tax(self):
        self._check(self.beside, 20.25, False)

    def test_a_reversal_on_another_security(self):
        # (the inferred rows net 19.06 - 19.06; the second is not counted)
        self._check(self.reversal, 19.06, True, net="0.00")
        _rc, text, _err = tjs(self.reversal, "estimate", "--province", "ON")
        self.assertIn("from the TAX rows, some inferred at 15%]", text)

    def test_a_cent_counted_from_inferred_rows_alone(self):
        # (each security: 0.027 of dividends, 0.0135 inferred, 0.00405 counted)
        self._check(self.cents, 0.01, True, net="0.03")

    def test_an_inferred_reversal_netted_against_paid_tax(self):
        # (33.75 paid less 19.062 inferred: it lowers the count, and is said)
        self._check(self.signed, 14.69, True, net="-19.06")


class TestEveryWindowSaysIt(unittest.TestCase):
    """A trust's distribution of a 2024 record date paid in January 2025
    beside a plain dividend paid the same day: the books count its
    income in 2024 and keep its TAX row on its 2025 pay date. Paid
    alone, its TAX row moves with it to 2024: 2025 has nothing to say."""

    @classmethod
    def setUpClass(cls):
        trust = div("January 6, 2025", "80.00", cur="CAD", activity="Distribution",
                    words="REC 12/30/24 DIST ON 100 SHS")
        rows = [trust, plain("January 6, 2025", "40.00", cur="CAD"), buy(cur="CAD")]
        _setup(cls, {"y2024": (rows, {"year": 2024}), "y2025": (rows, {"year": 2025}),
                     "alone": ([trust, buy(cur="CAD")], {"year": 2025})})

    _LINE = ("2025-01-06 ZZQX.TO (rbc.csv, income of 2024, tax of 2025): net 80.00, "
             "gross 94.12, foreign tax 14.12 CAD")

    def test_the_income_year(self):
        self.assertIn(self._LINE, _said(self.y2024))

    def test_the_tax_year(self):
        self.assertIn(self._LINE, _said(self.y2025))
        _rc, _text, err = tjs(self.y2025, "events")
        self.assertIn("Warning: 1 row at an assumed 15% withholding: gross and tax inferred", err)
        self.assertIn("TAX ZZQX.TO 2025-01-06", err)
        rc, out, _err = tjs(self.y2025, "slip-audit", "--json", check=False)
        self.assertEqual(rc, 1)
        self.assertEqual([(e["date"], e["income_date"], e["tax_date"], e["category"], e["tax"])
                          for e in json.loads(out)["assumed_withholding"]],
                         [("2025-01-06", "2024-12-30", "2025-01-06", "ca_div", 14.12)])
        est = _estimate(self.y2025)
        self.assertEqual((est["foreign_withholding_unpaired"]["withheld"],
                          est["foreign_withholding_inferred"]), (14.12, True))
        self.assertIn("a net 14.12 is inferred", " ".join(est["notes"]))
        self.assertNotIn("actual", est["ftc_source"])

    def test_both_legs_in_the_income_year(self):
        text = (self.alone / "reports" / "margin.sum").read_text()
        self.assertNotIn("assumed 15% withholding", text)
        rc, out, _err = tjs(self.alone, "slip-audit", "--json", check=False)
        self.assertIn(rc, (0, 1))
        self.assertEqual(json.loads(out)["assumed_withholding"], [])


class TestTheTotalsDateTheTax(unittest.TestCase):
    """A payment whose TAX leg moves with its income to the year before
    (a trust paid alone in January, its record date in December; a
    listed RIC's January dividend): divs-sum dates both legs as the slip
    audit and the income table do."""

    @classmethod
    def setUpClass(cls):
        trust = div("January 6, 2025", "80.00", cur="CAD", activity="Distribution",
                    words="REC 12/30/24 DIST ON 100 SHS")
        _setup(cls, {
            "trust": ([trust, buy(cur="CAD")], {"year": 2024}),
            "ric": ([div("January 6, 2025", "80.00"), buy()],
                    {"country": "usa", "year": 2024,
                     "settings": 'ric_january_dividends = ["ZZQX.US"]\n'})})

    def _dates(self, root, view):
        rc, out, err = tjs(root, view, "--json", check=False)
        self.assertIn(rc, (0, 1), err)
        return [(e["income_date"], e["tax_date"]) for e in json.loads(out)["assumed_withholding"]]

    def test_a_trust_paid_alone(self):
        for view in ("divs-sum", "slip-audit"):
            self.assertEqual(self._dates(self.trust, view), [("2024-12-30", "2024-12-30")], view)

    def test_a_listed_ric_january_dividend(self):
        self.assertEqual(self._dates(self.ric, "divs-sum"), [("2024-12-31", "2024-12-31")])


class TestTheAdvisoryReadsTheBooks(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls, {"p": ([div("March 14, 2024", "80.00"), buy()], {}),
                     "later": ([div("March 14, 2024", "80.00"), buy()], {"year": 2025}),
                     "us": ([div("March 14, 2024", "80.00"), buy()], {"country": "usa"})})

    def _advisories(self, root, *args):
        return json.loads(tjs(root, "sum", "--json", *args)[1])["readiness"].get("advisories")

    def test_the_run_log_removed(self):
        root = self.p.parent / "moved"
        shutil.copytree(self.p, root)
        logs = [p for p in (root / "work").iterdir() if p.name.endswith(".diag")]
        for p in logs:
            p.rename(p.with_name(p.name + ".kept"))
        # Removed since the run: refused, for what else the logs say the
        # books miss (TJ-6075). The advisory needs no log all the same.
        rc, _out, err = tjs(root, "sum", "--json", check=False)
        self.assertEqual(rc, 1, err)
        self.assertIn(".diag are not as the last `tjs run` left them", " ".join(err.split()))
        left_by_the_run(*logs)
        self.assertEqual([a["detail"] for a in self._advisories(root)],
                         ["margin: 1 dividend (ZZQX.US 2024-03-14) at an assumed 15% "
                          "withholding: gross and tax inferred"])

    def test_the_year_and_accounts_asked_for(self):
        self.assertIsNone(self._advisories(self.later))
        self.assertEqual(len(self._advisories(self.p, "margin")), 1)

    def test_the_fix_fits_the_country(self):
        self.assertIn("tjs slip-audit checks the year's totals",
                      self._advisories(self.p)[0]["fix"])
        us = json.loads(tjs(self.us, "estimate", "--json")[1])["readiness"]["advisories"]
        for fix in (self._advisories(self.us)[0]["fix"], us[0]["fix"]):
            self.assertNotIn("slip-audit", fix)
            self.assertIn("compare the year's totals with Form 1099-DIV or Form 1042-S", fix)


class TestEitherCopysMark(unittest.TestCase):
    """The slip audit reads a payment's mark on its base rows when the
    native book has none (a book written before the mark), and a book
    with none on either copy as no such payment."""

    @classmethod
    def setUpClass(cls):
        _setup(cls, {"p": ([div("March 14, 2024", "80.00"), buy()],
                           {"files": {"slips/slips.toml": slips(t5(gross="94.12", tax="14.12"))}})})

    def _copy(self, name):
        root = self.p.parent / name
        shutil.copytree(self.p, root, copy_function=shutil.copy2)
        return root

    def test_an_older_native_book(self):
        root = self._copy("older")
        self.assertEqual(set_mark(root / "work" / "margin_raw.json", ("DIVIDEND", "TAX"), "null"),
                         2)
        rc, out, err = tjs(root, "slip-audit", "--json", check=False)
        self.assertEqual(rc, 0, err)
        self.assertEqual([(e["net"], e["gross"], e["tax"])
                          for e in json.loads(out)["assumed_withholding"]], [(80.0, 94.12, 14.12)])
        _rc, text, _err = tjs(root, "slip-audit", "--details", check=False)
        self.assertIn("margin ZZQX.US 2024-03-14 (rbc.csv): net 80.00, gross 94.12, foreign tax "
                      "14.12 USD", text)

    def test_no_mark_on_either_copy(self):
        root = self._copy("none")
        for name in ("margin_raw.json", "margin_base.json"):
            self.assertEqual(set_mark(root / "work" / name, ("DIVIDEND", "TAX"), "null"), 2)
        rc, out, err = tjs(root, "slip-audit", "--json", check=False)
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["assumed_withholding"], [])


class TestAnotherMarkIsRefused(unittest.TestCase):
    """One reader per boundary; the file's time kept (`set_mark`)."""

    @classmethod
    def setUpClass(cls):
        _setup(cls, {"p": ([div("March 14, 2024", "80.00"), buy()], {})})

    def _copy(self, name):
        root = self.p.parent / name
        shutil.copytree(self.p, root, copy_function=shutil.copy2)
        return root

    def _refused(self, rc, err):
        self.assertEqual(rc, 2, err)
        self.assertIn("withholding_basis='guessed' is not 'assumed'", " ".join(err.split()))

    def test_the_book_loader(self):
        root = self._copy("loader")
        self.assertEqual(set_mark(root / "work" / "margin_raw.json", ("DIVIDEND", "TAX"),
                                  '"guessed"'), 2)
        rc, _out, err = tjs(root, "div-estimate", "--date", "2024-03-15", "--json", check=False)
        self._refused(rc, err)
        rc, _out, err = tool("taxjson_convert_tt", "work/margin_raw.json", "out.tt", cwd=root)
        self._refused(rc, err)
        self.assertFalse((root / "out.tt").exists())

    def test_the_estimates_dividend_leg(self):
        root = self._copy("leg")
        self.assertEqual(set_mark(root / "work" / "margin_base.json", ("DIVIDEND",),
                                  '"guessed"'), 1)
        self._refused(*tjs(root, "estimate", "--province", "ON", "--json", check=False)[::2])

    def test_the_gains_reader(self):
        root = self._copy("gains")
        self.assertEqual(set_mark(root / "work" / "margin_gains_wash.json", ("DIVIDEND",),
                                  '"guessed"'), 1)
        self._refused(*tool("taxjson_sum_gains", "--json", "work/margin_gains_wash.json",
                            cwd=root)[::2])

    def test_the_fx_ledger_and_the_sums_that_read_it(self):
        root = self._copy("fx")
        self.assertEqual(set_mark(root / "work" / "margin_raw.json", ("DIVIDEND", "TAX"),
                                  '"guessed"'), 2)
        self._refused(*tjs(root, "fx-cash", "--events", "--json", check=False)[::2])
        self._refused(*tjs(root, "sum", "--json", check=False)[::2])
        self._refused(*tjs(root, "estimate", "--province", "ON", "--json", check=False)[::2])

    def test_close_year_writes_no_lock(self):
        for name, book, actions in (("close", "margin_raw.json", ("DIVIDEND", "TAX")),
                                    ("closeb", "margin_base.json", ("DIVIDEND",))):
            root = self._copy(name)
            self.assertEqual(set_mark(root / "work" / book, actions, '"guessed"'), len(actions))
            self._refused(*tjs(root, "close-year", "--yes", check=False)[::2])
            self.assertFalse((root / "filed" / "2024.json").exists(), name)

    def test_taxjson_diff(self):
        root = self._copy("diff")
        edited = root / "edited.json"
        shutil.copy2(root / "work" / "margin_raw.json", edited)
        self.assertEqual(set_mark(edited, ("DIVIDEND",), '"guessed"'), 1)
        self._refused(*tool("taxjson_diff", "work/margin_raw.json", "edited.json", cwd=root)[::2])

    def test_missing_empty_and_null_read_as_none(self):
        root = self._copy("none")
        raw = root / "work" / "margin_raw.json"
        self.assertEqual(set_mark(raw, ("DIVIDEND",), '""'), 1)
        self.assertEqual(set_mark(raw, ("TAX",), "null"), 1)
        rc, out, err = tjs(root, "div-estimate", "--date", "2024-03-15", "--json", check=False)
        self.assertEqual(rc, 0, err)
        json.loads(out)


class TestSaidOnceInItsOwnWords(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls, {"p": ([div("March 14, 2024", "80.00", words=PIL),
                            div("June 14, 2024", "80.00", words=PIL), buy()], {})})

    def test_two_payments_in_lieu(self):
        _rc, _text, err = tjs(self.p, "dil-sum")
        self.assertIn("Warning: 2 payments in lieu at an assumed 15% withholding: gross and "
                      "tax inferred", err)
        _rc, text, _err = tjs(self.p, "sum")
        self.assertIn("! 2 payments in lieu at an assumed 15% withholding", text)

    def test_the_slip_audit(self):
        _rc, text, _err = tjs(self.p, "slip-audit", check=False)
        self.assertIn("! 2 payments in lieu at an assumed 15% withholding", text)
        _rc, out, _err = tjs(self.p, "slip-audit", "--json", check=False)
        self.assertEqual([e["action"] for e in json.loads(out)["assumed_withholding"]],
                         ["DIVIDEND_IN_LIEU", "DIVIDEND_IN_LIEU"])

    def test_close_year_once(self):
        root = self.p.parent / "closed"
        shutil.copytree(self.p, root, copy_function=shutil.copy2)
        _rc, text, err = tjs(root, "close-year", "--yes")
        both = text + err
        self.assertEqual(len(re.findall("at an assumed 15% withholding", both)), 1, both)
        self.assertIn("of it, 2 payments in lieu at an assumed 15% withholding", text)
        lock = json.loads((root / "filed" / "2024.json").read_text())
        self.assertEqual([e["action"] for e in lock["assumed_withholding"]],
                         ["DIVIDEND_IN_LIEU", "DIVIDEND_IN_LIEU"])


if __name__ == "__main__":
    unittest.main()
