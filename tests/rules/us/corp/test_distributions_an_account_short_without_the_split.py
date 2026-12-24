"""A `[[distributions]]` record-date count where the account sold more
than its unsplit count (US-CORP-13: one split applies to every account's
lots). cash bought 10 ZZQ and sold 15 after margin's 2:1 split, which
cash's export lacks: the lots across accounts hold cash's other 5; its own
pass, which reads its books alone, holds a short of 5, where a row was "the
position is short ... NOT applied". No row: the warning and the line to
add; with that line, "5 sh" (backlog TJ-6058).

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

DIST = '[[distributions]]\nsymbol = "ZZQ"\nrecord_date = 2025-06-30\nper_share = 0.10\n'
MARGIN = ("BUYSELL 2024-10-01 09:30:00 ZZQ 40 USD 10 -400 0\n"
          "SPLIT 2025-02-05 20:25:00 ZZQ ZZQ 2\n")
LINE = "SPLIT 2025-02-05 20:25:00 ZZQ ZZQ 2\n"


def _run(d, cash):
    """`tjs run --no-input` on a made-up US project, margin and cash
    taxable: the run's console and every report .sum, and `tjs sum
    --json`'s readiness."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    accounts_files_project(d, country="usa", accounts={"margin": "taxable", "cash": "taxable"},
                           files={"margin/a.tt": MARGIN, "cash/c.tt": cash})
    toml = Path(d, "taxjson.toml")
    toml.write_text(toml.read_text() + "\n" + DIST)
    code, out, err = inproc(d, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    sums = "".join(p.read_text() for p in Path(d, "reports").glob("*.sum"))
    code, js, jerr = inproc(d, "sum", "--json")
    assert code == 0, (js + jerr)[-2000:]
    return out + err, sums, json.loads(js)["readiness"]


class TestAnAccountShortWithoutTheSplit(unittest.TestCase):
    @rule(R.US_CORP_13)
    def test_no_row_on_the_short(self):
        buy = "BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n"
        sale = "BUYSELL 2025-03-03 09:30:00 ZZQ -15 USD 6 90 0\n"
        for added, want in (("", []), (LINE, [(0.5, "5 sh x 0.1/sh per [[distributions]]")])):
            with self.subTest(added=added), tempfile.TemporaryDirectory() as d:
                console, sums, ready = _run(d, buy + added + sale)
                rows = json.loads(Path(d, "work", "cash_base.json").read_text())["transactions"]
                self.assertEqual([(round(r["net_amount"], 2), r["description"].split(": ")[1])
                                  for r in rows if str(r.get("id", "")).startswith("DIST-")], want)
                self.assertNotIn("unapplied basis adjustment", console + sums)
                said = ("add it to cash's inputs as a .tt line at margin's date and time: "
                        + LINE.strip())
                self.assertEqual(said in console, not added, console)
                self.assertEqual(ready, {"complete": True, "issues": []})
                lots = json.loads(Path(d, "work", "cash_gains_wash.json").read_text())["inventory"]
                self.assertEqual([r["qty"] for r in lots if r["symbol"] == "ZZQ"], [5.0])


if __name__ == "__main__":
    unittest.main()
