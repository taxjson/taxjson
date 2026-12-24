"""The FOR THE RETURN rows have one form for a money cell in `--json`
(backlog TJ-5932): a float, never a negative zero, as `schedule3_return`
gives Canada's Schedule 3 columns (TJ-5911). The cells summed where they are
added (`permanently_denied`, `denied_contribution`, and every Form 8949
column of a US account's row and of the RETURN row) gave the int `0` for a
sum of nothing (no sale in the year) and `-0.0` for a float sum a hair below
zero, beside the other cells' `0.0`. So did Form 8949's part totals
(`filing.parts_8949`, and `tjs form-export --json`'s `part_I_totals`,
`part_II_totals` and each group's `totals`): the review of TJ-5932. The values
do not move: only their JSON form. src/taxjson/lib/filing_figures.py
`money_cell`, `return_figures`; src/taxjson/lib/tax_forms.py `build_8949`.

`tjs sum --json`'s `filing.totals` and `filing.accounts` carry these rows,
and so do `tjs estimate --json` and `tjs gains-base --json` (its
`totals.filing.totals`). A made-up
Canadian project of one taxable account with a buy and no sale in the year;
the rest by `return_figures` itself, a US year's Form 8949 lines made up.
"""
import json
import math
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_inproc import inproc
from _support.suite_projects import taxable_tt_project, us_tt_project
from _tmpfiles import private_dir
from taxjson.lib import filing_figures as FF


def _not_money(key):
    return key in ("account", "dispositions")


def _forms(test, rows, where):
    """Every money cell of `rows` (dicts; not `account` nor the count
    `dispositions`) a float with a plus sign, and its JSON text never `0`
    nor `-0.0`."""
    for row in rows:
        for k, v in row.items():
            if _not_money(k):
                continue
            with test.subTest(where=where, key=k):
                test.assertIs(type(v), float, v)
                if v == 0:
                    test.assertEqual(math.copysign(1.0, v), 1.0, v)
        text = json.dumps({k: v for k, v in row.items() if not _not_money(k)})
        test.assertNotIn("-0.0", text)
        test.assertNotRegex(text, r'": 0[,}]', text)


class TestAYearWithNoSale(unittest.TestCase):
    def _figures(self, country, files=()):
        return FF.return_figures({a: Path(f"{a}_gains.json") for a in files}, {},
                                 set(files), {}, False, year=2025, country=country,
                                 tax_date="settle")

    def test_the_return_row_of_each_country(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                total = self._figures(country)[6]
                self.assertTrue({"permanently_denied", "gain", "proceeds"} <= set(total))
                _forms(self, [total], f"{country} RETURN")
                self.assertTrue(all(v == 0 for v in total.values()))

    def test_an_account_with_no_sale(self):
        with mock.patch.object(FF, "load_dispositions", return_value=([], None)):
            for country in ("canada", "usa"):
                with self.subTest(country=country):
                    figures = self._figures(country, files=("margin",))
                    rows, total = figures[3], figures[6]
                    self.assertEqual([r["account"] for r in rows], ["margin"])
                    _forms(self, rows + [total], country)


class TestAUSSumAHairBelowZero(unittest.TestCase):
    def test_the_gain_is_0_0(self):
        # Form 8949's lines add to -2.7755575615628914e-17: shown, -0.0.
        lines = [{"proceeds": p, "cost": c, "adjustment": 0.0, "gain": g}
                 for p, c, g in ((0.1, 0.2, -0.1), (0.3, 0.0, 0.3), (0.0, 0.2, -0.2))]
        with mock.patch.object(FF, "filing_parts_8949", return_value=lines):
            total = FF.return_figures({}, {}, set(), {}, False, year=2025, country="usa",
                                      tax_date="settle")[6]
        self.assertEqual(total["gain"], 0.0)
        _forms(self, [total], "usa RETURN")

    def test_a_cell_keeps_its_value(self):
        for total in (0, 0.0, -0.0, -1e-17, 2.675, -42.52499999999999, 1234.5, -7):
            with self.subTest(total=total):
                cell = FF.money_cell(total)
                self.assertIs(type(cell), float)
                self.assertEqual(cell, FF.M.shown(total, 2))


class TestSumJson(unittest.TestCase):
    """The repro: `tjs sum --json` of a year with no taxable sale."""

    def test_filing_totals_and_accounts(self):
        root = taxable_tt_project(
            Path(private_dir()) / "p",
            tt="BUYSELL 2025-02-03 10:00:00 QZLS.TO 10 CAD 50.00 500.00 0\n")
        code, out, err = inproc(root, "run")
        self.assertEqual(code, 0, err[-2000:])
        for cmd, where in (("sum", ("filing",)), ("gains-base", ("totals", "filing"))):
            with self.subTest(cmd=cmd):
                code, out, err = inproc(root, cmd, "--json")
                self.assertEqual(code, 0, err[-2000:])
                filing = json.loads(out)
                for k in where:
                    filing = filing[k]
                _forms(self, [filing["totals"], *filing.get("accounts", [])], cmd)
                self.assertEqual(filing["totals"]["permanently_denied"], 0.0)


class TestForm8949PartsAddingToAHairBelowZero(unittest.TestCase):
    """A made-up US year: three short-term sales whose gains are -0.10,
    +0.30 and -0.20; Form 8949's Part I adds them to -2.8e-17, shown -0.0,
    and Part II holds no row (the int 0)."""

    BOOK = "".join(
        f"BUYSELL 2025-02-03 10:0{i}:00 {sym}.US 1 USD 10.00 -10.00 0\n"
        f"BUYSELL 2025-03-03 10:0{i}:00 {sym}.US -1 USD {sold} {sold} 0\n"
        for i, (sym, sold) in enumerate((("QZA", "9.90"), ("QZB", "10.30"), ("QZC", "9.80"))))

    @classmethod
    def setUpClass(cls):
        root = Path(private_dir()) / "p"
        root.mkdir()
        cls.root = us_tt_project(root, 2025, cls.BOOK)
        code, _out, err = inproc(cls.root, "run", "--no-input")
        assert code == 0, err[-2000:]

    def _doc(self, *argv):
        code, out, err = inproc(self.root, *argv, "--json")
        self.assertEqual(code, 0, err[-2000:])
        return json.loads(out)

    def test_sum_s_part_rows(self):
        filing = self._doc("sum")["filing"]
        parts = filing["parts_8949"]
        self.assertEqual([(p["part"], p["dispositions"]) for p in parts], [("I", 3)])
        _forms(self, [{k: p[k] for k in ("proceeds", "cost", "adjustment", "gain")}
                      for p in parts], "sum parts_8949")
        self.assertEqual(parts[0]["gain"], 0.0)
        _forms(self, [filing["totals"]], "sum RETURN")

    def test_form_export_s_part_totals(self):
        doc = self._doc("form-export")
        self.assertEqual(len(doc["part_I"]), 3)
        self.assertEqual(sorted(r["gain"] for r in doc["part_I"]), [-0.2, -0.1, 0.3])
        _forms(self, [doc["part_II_totals"]], "form-export Part II, no row")
        _forms(self, [doc["part_I_totals"], *(g["totals"] for g in doc["groups"])],
               "form-export Part I")
        self.assertEqual(doc["part_I_totals"]["gain"], 0.0)


if __name__ == "__main__":
    unittest.main()
