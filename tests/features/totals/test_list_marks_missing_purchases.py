"""`tjs run`'s console scoped to the tax year (owner feedback from a
new-user run).

* Positions that go short with no purchase in the files are listed one
  by one only when they bear on the project's year — a row of the year
  draws on the missing purchase or touches the position at all, or
  (Canada) another taxable account of its ACB pool trades the symbol
  that year: the test find-missing-history sorts its sections by
  (lib/missing_history.classify_year_shorts). The rest are ONE `Info:`
  line naming `find-missing-history --write-missing-history
  --outside-year`, which records them; the .diag / .sum keep every
  line.
* An engine message is shown once per run whichever pass says it.
* Whole lines in order through a pipe; the checks before the first
  stage under a step; a failed stage's headline repeated in the run's
  last line; the Questrade codes note one code per line.

Every fixture is synthetic: invented tickers, fake account ids (each
line marked pii-ok), small amounts.

Formerly: test_fix_mhscope"""
import json
import shutil
import unittest
from _support.ib_missing_history import _CUR, _ib, _make, _tj


def _sfx(country):
    return ".TO" if country == "canada" else ".US"


class TestListMarksMissingHistory(unittest.TestCase):
    """`tjs list` tells a purchase missing from the files (a sale
    with nothing to close) from a real short (the broker marks it, IB
    code O), with the pairs find-missing-history reports.

    Formerly: test_fix_mhscope.TestListMarksMissingHistory"""

    def test_both_countries(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                self._check(country)

    def _check(self, country):
        sx = _sfx(country)
        tmp, root = _make(country)
        self.addCleanup(shutil.rmtree, tmp, True)
        csv = root / "inputs" / "margin" / "ib_margin.csv"
        csv.write_text(csv.read_text() + _ib(
            "U5550001", [("QSHO", "2025-03-10", -10, 8, 0, "O")],  # pii-ok
            _CUR[country]).split("Code\n", 1)[1])
        r = _tj(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        suspects = {f"QOPN{sx}", f"QPAS{sx}", f"QXYZ{sx}", f"QRGL{sx}",
                    f"QRGT{sx}"}
        # Both engines report broker-marked closes by hand, without
        # inventing holdings. QABC's later purchase and QSHO's genuine
        # short retain their own quantities and costs.
        for extra in ((), ("--date", "2025-12-31")):
            doc = json.loads(_tj(root, "list", "--json", *extra).stdout)
            got = {x["symbol"]: x for x in doc["rows"]}
            self.assertEqual(set(got), {f"QABC{sx}", f"QSHO{sx}"}, (extra, got))
            self.assertFalse(suspects & set(got), got)
            self.assertEqual((got[f"QABC{sx}"]["qty"], got[f"QABC{sx}"]["cost"]),
                             (50.0, 226.0))
            self.assertEqual((got[f"QSHO{sx}"]["qty"], got[f"QSHO{sx}"]["cost"]),
                             (-10.0, -79.0))
            for row in got.values():
                self.assertFalse(row["missing_history_suspect"])
                self.assertEqual(row["deferred_wash"], 0.0)
        earlier = json.loads(_tj(root, "list", "--json", "--date", "2025-03-01").stdout)
        self.assertEqual([(x["symbol"], x["qty"]) for x in earlier["rows"]],
                         [(f"QABC{sx}", 50.0)])
        r = _tj(root, "list")
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(ln for ln in r.stdout.splitlines()
                    if f"QSHO{sx}" in ln)
        self.assertNotIn("missing history", line)
        for extra in ((), ("--details",)):
            r = _tj(root, "list", "--negative", *extra)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"QSHO{sx}", r.stdout)
            self.assertIn("1 position(s)", r.stdout)
            self.assertNotIn("Missing history (a sale with no purchase", r.stdout)
            for sym in suspects | {f"QABC{sx}"}:
                self.assertNotIn(sym, r.stdout)
        # The historical evidence remains available, separate from the
        # actual holdings and from the broker-marked genuine short.
        fmh = _tj(root, "find-missing-history", "--year", "2025").stdout
        trunc = fmh.split("TRUNCATED HISTORY", 1)[1]
        for sym in suspects | {f"QABC{sx}"}:
            self.assertIn(sym, trunc)
        self.assertNotIn(f"QSHO{sx}", trunc)
        self.assertIn(f"QSHO{sx}", fmh.split("TRUNCATED HISTORY", 1)[0])
        self.assertIn("tjs find-missing-history --write-purchases", fmh)
        if country == "canada":
            self.assertIn("As the run applies it", " ".join(trunc.split()))
        # Current-year taxable QXYZ is manual; earlier and sheltered
        # suspect sales, and the genuine open short, enter no form gain.
        r = _tj(root, "form-export", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        form = json.loads(r.stdout)
        manual, = form["manual_reporting_required"]
        self.assertEqual((manual["symbol"], manual["direction"], manual["qty"],
                          manual["proceeds"]), (f"QXYZ{sx}", "LONG", 10.0, 499.0))
        self.assertEqual(manual["unknown_cost_from"], [
            {"account": "margin", "date": "2025-05-01", "marked_close": True,
             "quantity": 10.0, "symbol": f"QXYZ{sx}"}])
        self.assertNotIn("gain", manual)
        self.assertEqual(form["manual_proceeds"], 499.0)
        self.assertEqual(form["gain_unrounded"], 18.0)
        self.assertIn("NOT in the form rows or totals", r.stderr)


if __name__ == "__main__":
    unittest.main()
