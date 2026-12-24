"""Schedule 3's exact sums and its cells, end to end: projects built by
`tjs run` and the commands that read them. The cells of rows a floor or
an exact half cent decides (src/taxjson/lib/tax_forms.py `_foot_cells`,
`_unfooted`, `schedule3_disposition`, `build_schedule3`; src/taxjson/lib/
gains_cra.py `_denial_notes`): a fully denied sale whose commission is
over its price, a gain of 1.005 above proceeds of 1.004 (a pool a return
of capital left at -0.001), a written call's commission, a deemed gain, a
denial partly for good, an ALLOWLOSS line over two fills. The readers of
one security's gains of 0.1, 0.7 and 0.005 (0.805: 0.81 by the account's
rule and by Schedule 3's): `tjs sum`'s account rows and totals, the .sum
report, the split gains files, `tjs estimate`, close-year's lock and
`tjs check-filed` (src/taxjson/lib/gain_summary.py `summarize_gains`,
src/taxjson/bin/taxjson_sum_gains.py `_ticker_rows`, src/taxjson/cli/
estimate.py `_account_rows`, src/taxjson/bin/taxjson_split_gains.py
`split_for_account`, src/taxjson/lib/filed_locks.py
`aggregates_from_gains`, src/taxjson/bin/taxjson_filed.py
`write_snapshot`), and `tjs carryover` on a loss of 0.805 the year
before (src/taxjson/bin/taxjson_carryover.py `yearly_nets`) and on the
claim of a carried loss's last half cent (`build_canada_ledger`). Backlog
TJ-5334, TJ-5056.

All data is synthetic (made-up tickers, made-up rates).
"""
import datetime
import json
import unittest

from _planted_rates import plant
from _support.filing_mixed_currency_project import Project

SETTINGS = ('[settings]\nlocal_timezone = "America/Toronto"\nyear = 2025\n'
            'country = "canada"\nbase_currency = "CAD"\nsource_currencies = ["USD"]\n'
            'option_grant_timing_since = 2024\n')

CELLS_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2025-06-10 10:00:00 ZZQ.TO -1 CAD 2 -0.005 2.005
BUYSELL 2025-06-11 10:00:00 ZZQ.TO 1 CAD 2 2 0
BUYSELL 2025-01-06 10:00:00 ZZT.TO 1 CAD 10 10 0
BUYSELL 2025-06-10 10:00:00 ZZT.TO -1 CAD 1 -0.25 1.25
BUYSELL 2025-06-11 10:00:00 ZZT.TO 1 CAD 1 1 0
BUYSELL 2025-01-06 10:00:00 ZZR.TO 1 CAD 9.999 9.999 0
ADJUST 2025-06-10 10:00:00 ZZR.TO CAD -10.00 type=roc
BUYSELL 2025-06-11 10:00:00 ZZR.TO -1 CAD 1.004 1.004 0
BUYSELL 2025-01-06 10:00:00 ZZV.TO 1 CAD 10 10 0
ADJUST 2025-06-10 10:00:00 ZZV.TO CAD -11.00 type=roc
BUYSELL 2025-01-06 10:00:00 ZZD.TO 7 CAD 10 70 0
BUYSELL 2025-06-10 10:00:00 ZZD.TO -7 CAD 9.995 69.965 0
BUYSELL 2025-06-11 10:00:00 ZZD.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZE.TO 1 CAD 10 10 0
BUYSELL 2025-06-10 10:00:00 ZZE.TO -1 CAD 9.995 9.995 0
BUYSELL 2025-06-11 10:00:00 ZZE.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZL.TO 2 CAD 10 20 0
BUYSELL 2025-06-10 10:00:00 ZZL.TO -1 CAD 9.985 9.985 0
BUYSELL 2025-06-10 11:00:00 ZZL.TO -1 CAD 9.985 9.985 0
BUYSELL 2025-06-11 10:00:00 ZZL.TO 2 CAD 10 20 0
ALLOWLOSS 2025-06-10 ZZL.TO reason="synthetic"
BUYSELL 2025-06-12 10:00:00 ZZS251219C00050000.US -1 USD 0.02 1 1
"""

CELLS_TFSA = "BUYSELL 2025-06-12 10:00:00 ZZD.TO 6 CAD 10 60 0\n"

# One security's three sales, gains 0.1, 0.7 and 0.005; three
# securities' one each in the second account.
SHARED_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZQ.TO 3 CAD 10 30 0
BUYSELL 2025-06-10 10:00:00 ZZQ.TO -1 CAD 10.10 10.10 0
BUYSELL 2025-06-11 10:00:00 ZZQ.TO -1 CAD 10.70 10.70 0
BUYSELL 2025-06-12 10:00:00 ZZQ.TO -1 CAD 10.005 10.005 0
"""

SECOND_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZA.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZB.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZC.TO 1 CAD 10 10 0
BUYSELL 2025-06-10 10:00:00 ZZA.TO -1 CAD 10.10 10.10 0
BUYSELL 2025-06-11 10:00:00 ZZB.TO -1 CAD 10.70 10.70 0
BUYSELL 2025-06-12 10:00:00 ZZC.TO -1 CAD 10.005 10.005 0
"""

# A share's gain of 0.6 and an option's of 0.205 (a float sum, 0.80499...).
OPTION_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2025-06-10 10:00:00 ZZQ.TO -1 CAD 10.60 10.60 0
BUYSELL 2025-01-06 10:00:00 ZZO251219C00010000.TO 1 CAD 0.10 10.00 0
BUYSELL 2025-06-11 10:00:00 ZZO251219C00010000.TO -1 CAD 0.10205 10.205 0
"""

# A loss of 0.1, 0.7 and 0.005 in 2024; the same gains in 2025.
PRIOR_TT = """\
BUYSELL 2024-01-08 10:00:00 ZZQ.TO 3 CAD 10 30 0
BUYSELL 2024-06-10 10:00:00 ZZQ.TO -1 CAD 9.90 9.90 0
BUYSELL 2024-06-11 10:00:00 ZZQ.TO -1 CAD 9.30 9.30 0
BUYSELL 2024-06-12 10:00:00 ZZQ.TO -1 CAD 9.995 9.995 0
BUYSELL 2025-01-06 10:00:00 ZZR.TO 3 CAD 10 30 0
BUYSELL 2025-06-10 10:00:00 ZZR.TO -1 CAD 10.10 10.10 0
BUYSELL 2025-06-11 10:00:00 ZZR.TO -1 CAD 10.70 10.70 0
BUYSELL 2025-06-12 10:00:00 ZZR.TO -1 CAD 10.005 10.005 0
"""

# An ALLOWLOSS sale of two fills, each the rule's 0.0125 of the sale's
# 0.0249 (ZZF); two losses of 0.01 and 0.006, half of each denied for good
# (ZZH, ZZJ: one bought back here, one in the tfsa); a deemed gain and a
# sale of one security, each footing alone (ZZG: ACB -1.003 by a return of
# capital, the share sold for 1.003).
NOTES_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZF.TO 2 CAD 10 20.0049 0.0049
BUYSELL 2025-06-10 10:00:00 ZZF.TO -1 CAD 9.99 9.99 0
BUYSELL 2025-06-10 11:00:00 ZZF.TO -1 CAD 9.99 9.99 0
BUYSELL 2025-06-11 10:00:00 ZZF.TO 2 CAD 10 20 0
ALLOWLOSS 2025-06-10 ZZF.TO reason="synthetic"
BUYSELL 2025-01-06 10:00:00 ZZH.TO 2 CAD 10 20 0
BUYSELL 2025-06-10 10:00:00 ZZH.TO -2 CAD 9.995 19.99 0
BUYSELL 2025-06-11 10:00:00 ZZH.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZJ.TO 2 CAD 10 20 0
BUYSELL 2025-06-10 10:00:00 ZZJ.TO -2 CAD 9.997 19.994 0
BUYSELL 2025-06-11 10:00:00 ZZJ.TO 1 CAD 10 10 0
BUYSELL 2025-01-06 10:00:00 ZZG.TO 1 CAD 10 10 0
ADJUST 2025-06-10 10:00:00 ZZG.TO CAD -11.003 type=roc
BUYSELL 2025-06-11 10:00:00 ZZG.TO -1 CAD 1.003 1.003 0
"""

NOTES_TFSA = ("BUYSELL 2025-06-12 10:00:00 ZZH.TO 1 CAD 10 10 0\n"
              "BUYSELL 2025-06-12 10:00:00 ZZJ.TO 1 CAD 10 10 0\n")

# Gains of 1099511627776 and 0.0049: their exact sum's float is spelled
# 1099511627776.005. Gains of 17592186044416 and 0.005: an exact half,
# whose float is spelled 17592186044416.004.
LARGE_TT = """\
BUYSELL 2025-01-06 10:00:00 ZZQ.TO 2 CAD 1 2 0
BUYSELL 2025-06-10 10:00:00 ZZQ.TO -1 CAD {big} {big} 0
BUYSELL 2025-06-11 10:00:00 ZZQ.TO -1 CAD {small} {small} 0
"""

# A loss of 10.005 in 2022 (10.01), claimed as 10.00 in 2023 and 0.01 in
# 2024; a loss of 2.00 in 2025.
SPLIT_CLAIM_TT = """\
BUYSELL 2022-01-10 10:00:00 ZZQ.TO 1 CAD 20 20 0
BUYSELL 2022-06-12 10:00:00 ZZQ.TO -1 CAD 9.995 9.995 0
BUYSELL 2023-01-10 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2023-06-12 10:00:00 ZZQ.TO -1 CAD 25 25 0
BUYSELL 2024-01-06 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2024-06-12 10:00:00 ZZQ.TO -1 CAD 25 25 0
BUYSELL 2025-01-06 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2025-06-12 10:00:00 ZZQ.TO -1 CAD 8 8 0
"""

# Losses of 0.10, 0.70 and 0.005 in three years, nothing claimed.
THREE_YEARS_TT = """\
BUYSELL 2022-01-10 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2022-06-12 10:00:00 ZZQ.TO -1 CAD 9.90 9.90 0
BUYSELL 2023-01-10 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2023-06-12 10:00:00 ZZQ.TO -1 CAD 9.30 9.30 0
BUYSELL 2024-01-10 10:00:00 ZZQ.TO 1 CAD 10 10 0
BUYSELL 2024-06-12 10:00:00 ZZQ.TO -1 CAD 9.995 9.995 0
BUYSELL 2025-01-06 10:00:00 ZZR.TO 1 CAD 1 1 0
"""

CELLS = ("proceeds", "acb", "outlays", "gain")


def _rates() -> str:
    """USD/CAD 1.3450 on every day: the write's 2.00 gross is 2.69, its
    commission and gain 1.345 each."""
    day, out = datetime.date(2023, 12, 20), []
    while day <= datetime.date(2026, 1, 10):
        out.append(f"{day.isoformat()} 12:00:00 USD CAD 1.3450 boc\n")
        day += datetime.timedelta(days=1)
    return "".join(out)


def _project(files, extra=""):
    """A project of `files` ({account: its trades.tt}; tfsa sheltered,
    the others taxable; `extra` the end of its taxjson.toml), built by
    `tjs run`."""
    toml = SETTINGS + "".join(
        f'[accounts.{a}]\ntype = "{"sheltered" if a == "tfsa" else "taxable"}"\n'
        for a in files) + extra
    p = Project(files=files, toml=toml, planted=False)
    plant(p.root / "work" / "to_base.csv", _rates(), p.home)
    p.run()
    return p


def _row(doc, symbol):
    rows = [r for r in doc["rows"] if r["symbol"] == symbol]
    assert len(rows) == 1, (symbol, rows)
    return rows[0]


def _cells(row):
    return tuple(row[k] for k in CELLS)


class TestTheCellsOfARun(unittest.TestCase):
    """The rows a floor or a half cent decides, in `tjs form-export` and
    `tjs gains-cra` alike, and the filing position `tjs sum` states."""

    @classmethod
    def setUpClass(cls):
        cls.p = _project({"margin": CELLS_TT, "tfsa": CELLS_TFSA})
        cls.form = cls.p.json("form-export")
        cls.cra = cls.p.json("gains-cra")
        cls.sum = cls.p.json("sum")

    def _both(self, symbol):
        return _row(self.form, symbol), _row(self.cra, symbol)

    def test_a_fully_denied_sale_whose_commission_is_over_the_price(self):
        # 2.00 gross, a commission of 2.005, the loss of 10.005 denied: the
        # ACB never below 0.00, OUTLAYS gives the cent (it showed -0.01 /
        # 2.01); a quarter over (1.00, commission 1.25) the same way.
        for symbol, want in (("ZZQ.TO", (2.0, 0.0, 2.0, 0.0)),
                             ("ZZT.TO", (1.0, 0.0, 1.0, 0.0))):
            for row in self._both(symbol):
                with self.subTest(symbol=symbol):
                    self.assertEqual(_cells(row), want)

    def test_a_half_cent_gain_above_its_proceeds(self):
        # A pool left at -0.001 by a return of capital, sold for 1.004:
        # GAIN 1.01 (it was made 1.00 to foot) and the row says it does
        # not foot.
        form, cra = self._both("ZZR.TO")
        self.assertEqual(_cells(form), (1.0, 0.0, 0.0, 1.01))
        self.assertIn("do not foot by -0.01", form["notes"])
        self.assertEqual(_cells(cra), (1.0, 0.0, 0.0, 1.01))
        self.assertIn("unfooted", cra["note_kinds"])
        # The export's text says so: the essentials, and the notes under
        # --details (whose "Every row foots" names the exception).
        r = self.p.tjs("form-export")
        self.assertIn("1 row(s) whose cells do not foot", r.stdout)
        r = self.p.tjs("form-export", "--details")
        self.assertIn("Except ZZR.TO: its GAIN(LOSS) is the allowed gain cut half up", r.stdout)
        self.assertIn("do not foot by -0.01", r.stdout)

    def test_gains_base_and_the_return_tables_say_it(self):
        # `tjs gains-base`: the row's note in --json, a mark on its GAIN
        # and why under --details; `tjs sum --details` and `tjs estimate
        # --details`: the legend's GAIN = PROCEEDS − TOTAL COST excepted on
        # the line (TJ-5334).
        base = self.p.json("gains-base")
        (row,) = [r for r in base["rows"] if r["symbol"] == "ZZR.TO"]
        self.assertIn("do not foot by -0.01", row["unfooted"])
        self.assertEqual([r["symbol"] for r in base["rows"] if r["unfooted"]], ["ZZR.TO"])
        text = self.p.tjs("gains-base", "--details").stdout
        self.assertIn("1.01‡", text)
        self.assertIn("ZZR.TO: rounding: the cells do not foot by -0.01", text)
        for cmd in (("sum",), ("estimate", "--province", "ON")):
            with self.subTest(cmd=cmd[0]):
                out = " ".join(self.p.tjs(*cmd, "--details").stdout.split())
                self.assertIn("(13199/13200): its GAIN is 0.01 above PROCEEDS − TOTAL COST", out)
                self.assertIn("And so the RETURN row: its GAIN is 0.01 above PROCEEDS − TOTAL "
                              "COST.", out)

    def test_a_written_call_and_a_deemed_gain(self):
        # The write's commission's own cut 1.35 would put the ACB at -0.01:
        # OUTLAYS 1.34. A return of capital 1.00 over the ACB: proceeds 0,
        # ACB -1.00 (ITA s.40(3)).
        for symbol, want in (("ZZS251219C00050000.US", (2.69, 0.0, 1.34, 1.35)),
                             ("ZZV.TO", (0.0, -1.0, 0.0, 1.0))):
            for row in self._both(symbol):
                with self.subTest(symbol=symbol):
                    self.assertEqual(_cells(row), want)

    def test_a_denial_partly_for_good(self):
        # 0.035 denied, 0.03 of it for good (six bought back in the tfsa):
        # both notes, the deferred 0.01 too; a lone 0.005 denied, its note.
        form, cra = self._both("ZZD.TO")
        self.assertEqual(form["denied"], 0.04)
        self.assertIn("superficial loss 0.01 denied", form["notes"])
        self.assertIn("superficial loss 0.03 PERMANENTLY", form["notes"])
        self.assertEqual([k for k in cra["note_kinds"] if k.startswith("denied")],
                         ["denied", "denied_permanent"])
        form, cra = self._both("ZZE.TO")
        self.assertEqual(form["denied"], 0.01)
        self.assertIn("superficial loss 0.01 denied", form["notes"])
        self.assertIn("denied", cra["note_kinds"])

    def test_an_allowloss_line_over_two_fills(self):
        # Two fills of 0.015 the rule would deny: 0.03 in the form, as in
        # `tjs sum` (each cut first made 0.04).
        fp = _row(self.form, "ZZL.TO")["filing_positions"]
        self.assertEqual([f["would_disallow"] for f in fp], [0.03])
        self.assertIn("would deny 0.03", fp[0]["note"])
        self.assertEqual([f["would_disallow"] for f in self.sum["filing_positions"]], [0.03])


class TestNotesAWholeSaleAndAGroupedRow(unittest.TestCase):
    """An ALLOWLOSS sale's own figure; a denial split in parts whole cents
    would misstate; a deemed gain and a sale in one row that cannot foot:
    every reader says the same."""

    @classmethod
    def setUpClass(cls):
        cls.p = _project({"margin": NOTES_TT, "tfsa": NOTES_TFSA})
        cls.form = cls.p.json("form-export")
        cls.cra = cls.p.json("gains-cra")

    def test_an_allowloss_sale_s_own_figure(self):
        # The gains file's sale figure 0.0249 is 0.02 in the form, as in
        # `tjs sum` (its two fills' 0.0125 added made 0.03).
        fp = _row(self.form, "ZZF.TO")["filing_positions"]
        self.assertEqual([f["would_disallow"] for f in fp], [0.02])
        self.assertIn("would deny 0.02", fp[0]["note"])
        self.assertEqual([f["would_disallow"] for f in self.p.json("sum")["filing_positions"]],
                         [0.02])

    def test_a_split_whole_cents_would_misstate(self):
        # Half of each loss denied for good: 0.005 + 0.005 (a denial of
        # 0.01) and 0.003 + 0.003 (0.006, 0.01): each part at its own
        # places in the export and gains-cra, text, --json and --csv.
        csv = self.p.root / "cra.csv"
        r = self.p.tjs("gains-cra", "--csv", str(csv))
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        csv_text = csv.read_text(encoding="utf-8")
        cra_text = " ".join(self.p.tjs("gains-cra").stdout.split())
        export_text = self.p.tjs("form-export", "--details").stdout
        for symbol, part in (("ZZH.TO", "0.005"), ("ZZJ.TO", "0.003")):
            with self.subTest(symbol=symbol):
                form, cra = _row(self.form, symbol), _row(self.cra, symbol)
                self.assertEqual((form["denied"], cra["denied"]), (0.01, 0.01))
                for notes in (form["notes"], "; ".join(cra["notes"]), export_text, csv_text):
                    self.assertIn(f"superficial loss {part} ", notes)
                    self.assertNotIn("superficial loss 0.01 ", notes)
                    self.assertNotIn("superficial loss 0.00 ", notes)
                self.assertIn(f"superficial loss {part} PERMANENTLY", form["notes"])
                self.assertNotIn("_denial_parts", cra)
        self.assertIn("superficial loss denied (2 rows, 0.008 CAD in all)", cra_text)
        self.assertIn("superficial loss denied for good (2 rows, 0.008 CAD in all;", cra_text)

    def test_a_deemed_gain_and_a_sale_in_one_row(self):
        # Each foots alone; their row (1.00 / -1.00 / 0.00 / 2.01) does
        # not, its ACB held at the deemed gain's: the note names it.
        form = _row(self.form, "ZZG.TO")
        self.assertEqual(_cells(form), (1.0, -1.0, 0.0, 2.01))
        self.assertIn("not shown below the deemed gain's -1.00", form["notes"])
        self.assertNotIn("neither the ACB nor OUTLAYS", form["notes"])
        out = " ".join(self.p.tjs("gains-cra").stdout.split())
        self.assertIn("(13199/13200): its GAIN is 0.01 above PROCEEDS − TOTAL COST", out)


class TestTheReadersOfAHalfCent(unittest.TestCase):
    """One security's gains of 0.1, 0.7 and 0.005 (margin) and three
    securities' (second): each account's realized gain 0.805 cut once to
    0.81, Schedule 3's rows 0.81 too; every reader says 0.81."""

    @classmethod
    def setUpClass(cls):
        cls.p = _project({"margin": SHARED_TT, "second": SECOND_TT})
        cls.sum = cls.p.json("sum")
        cls.est = cls.p.json("estimate", "--province", "ON")

    def test_the_account_rows_and_totals(self):
        for doc in (self.sum, self.est):
            accts = {a["account"]: a for a in doc["accounts"]}
            for name in ("margin", "second"):
                with self.subTest(account=name):
                    self.assertEqual((accts[name]["realized"], accts[name]["stock"]),
                                     (0.81, 0.81))
        self.assertEqual(self.sum["totals"]["realized"], 1.62)
        form = self.p.json("form-export")
        self.assertEqual(form["totals"]["gain_13200"], 1.62)

    def test_the_sum_reports_and_the_split_files(self):
        for acct in ("margin", "second"):
            text = (self.p.root / "reports" / f"{acct}_wash.sum").read_text(encoding="utf-8")
            total = [ln.split() for ln in text.splitlines() if ln.split()[:1] == ["TOTAL"]]
            with self.subTest(account=acct):
                # TOTAL, TOTAL_COST, TOTAL_PROCEED, TOTAL_GAIN, CAP_GAIN.
                self.assertEqual(total[0][1:6], ["0.81", "30.00", "30.81", "0.81", "0.81"])
                doc = json.loads((self.p.root / "work" / f"{acct}_gains_wash.json")
                                 .read_text(encoding="utf-8"))
                self.assertEqual(doc["summary"]["total_gain"], 0.81)
                # The report's asset block (its trades' float sum made 0.80).
                self.assertIn("Total Realized Gain:                  0.81 CAD", text)

    def test_the_audit(self):
        # `tjs audit --json`'s total gain of the margin account: its gains
        # of 0.1, 0.7 and 0.005 added exactly, 0.805, 0.81 (a float sum
        # made 0.80).
        doc = self.p.json("audit", "--account", "margin")
        self.assertEqual(doc["total_gain"], 0.81)

    def test_the_lock_and_its_check(self):
        r = self.p.tjs("close-year", "--yes", "--force")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lock = json.loads((self.p.root / "filed" / "2025.json").read_text(encoding="utf-8"))
        for name in ("margin", "second"):
            with self.subTest(account=name):
                self.assertEqual(lock["accounts"][name]["realized"], 0.81)
                self.assertEqual(lock["accounts"][name]["form_lines"]["13200"], 0.81)
        # The accounts' 0.805 each, added and cut once; the return's rows.
        self.assertEqual(lock["totals"]["realized"], 1.61)
        self.assertEqual(lock["return_row"]["realized"], 1.62)
        r = self.p.tjs("check-filed")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])

    def test_a_share_s_gain_and_an_option_s(self):
        # The account's NON-OPT 0.60 and OPTION 0.21 are 0.805 exactly:
        # REALIZED 0.81 in `tjs sum`, `tjs estimate` and the .sum report.
        p = _project({"margin": OPTION_TT})
        for doc in (p.json("sum"), p.json("estimate", "--province", "ON")):
            (acct,) = doc["accounts"]
            self.assertEqual((acct["realized"], acct["stock"], acct["option"]), (0.81, 0.6, 0.21))
        text = (p.root / "reports" / "margin_wash.sum").read_text(encoding="utf-8")
        self.assertIn("TOTAL REALIZED GAIN:                     0.81 CAD", text)


class TestASumAFloatCannotHold(unittest.TestCase):
    """Two gains whose exact sum a float cannot hold to the cent: each
    reader cuts that sum, never its float (TJ-5056)."""

    def test_both_ways(self):
        for big, small, want in (("1099511627777", "1.0049", 1099511627776.0),
                                 ("17592186044417", "1.005", 17592186044416.01)):
            with self.subTest(want=want):
                p = _project({"margin": LARGE_TT.format(big=big, small=small)})
                filing = p.json("sum")["filing"]
                self.assertEqual((filing["engine_gain_unrounded"],
                                  filing["totals"]["gain"]), (want, want))
                rows = p.json("carryover")["rows"]
                self.assertEqual([(r["net_gain"], r["engine_net_gain"]) for r in rows],
                                 [(want, want)])
                doc = json.loads((p.root / "work" / "margin_gains_wash.json")
                                 .read_text(encoding="utf-8"))
                self.assertEqual(doc["summary"]["total_gain"], want)
                self.assertEqual(p.json("audit", "--account", "margin")["total_gain"], want)
                self.assertIn(f"total gain {want:,.2f}",
                              " ".join(p.tjs("audit", "--account", "margin").stdout.split()))
                self.assertNotIn("unrounded total gain", p.tjs("form-export", "--details").stdout)
                r = p.tjs("close-year", "--yes", "--force")
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                lock = json.loads((p.root / "filed" / "2025.json").read_text(encoding="utf-8"))
                self.assertEqual((lock["accounts"]["margin"]["realized"],
                                  lock["totals"]["realized"]), (want, want))


class TestALossOverThreeYears(unittest.TestCase):
    """`tjs carryover`: losses of 0.10, 0.70 and 0.005 in three years
    carry 0.805 into 2025, 0.81 (a float balance carried 0.80)."""

    def test_the_balance(self):
        doc = _project({"margin": THREE_YEARS_TT}).json("carryover")
        self.assertEqual([r["carryforward_balance"] for r in doc["rows"]],
                         [0.1, 0.8, 0.81, 0.81])
        self.assertEqual(doc["final_carryforward"], 0.81)

    def test_a_claim_of_the_last_half_cent(self):
        # 10.00 of the 2022 loss of 10.005 claimed in 2023 leaves 0.005,
        # a cent (0.01), which the 2024 claim of 0.01 takes: nothing is
        # left, nothing carried back from 2025, and 2.00 closes 2025 in the
        # carryover, the estimate and the lock (the exact ledger skipped
        # the claim at 0.005: 2024 applied 0.00, 2025 carried 0.01 back to
        # it and the lock closed 1.99).
        p = _project({"margin": SPLIT_CLAIM_TT},
                     "\n[carryover]\nclaimed = {2023 = 10.00, 2024 = 0.01}\n")
        rows = {r["year"]: r for r in p.json("carryover")["rows"]}
        self.assertEqual((rows[2024]["claimed_applied"], rows[2024]["carryforward_balance"]),
                         (0.01, 0.0))
        self.assertEqual((rows[2025]["carried_back"], rows[2025].get("carried_back_to")),
                         (0.0, None))
        self.assertEqual(rows[2025]["carryforward_balance"], 2.0)
        est = p.json("estimate", "--province", "ON")["estimate"]
        self.assertEqual(est["losses_carried_forward"], 2.0)
        r = p.tjs("close-year", "--yes", "--force")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lock = json.loads((p.root / "filed" / "2025.json").read_text(encoding="utf-8"))
        ncl = lock["carryforwards"]["net_capital_loss"]
        self.assertEqual(ncl["closing"], 2.0)
        self.assertNotIn("carried_back", ncl)
        self.assertNotIn("carried_back_to", ncl)


class TestALossOfAHalfCentTheYearBefore(unittest.TestCase):
    """`tjs carryover`: a 2024 loss of 0.805 is a net of -0.81 and a
    carryforward of 0.81 (floats made -0.80 and 0.80); 2025's gains of
    0.805 the books' 0.81 beside the return's."""

    @classmethod
    def setUpClass(cls):
        cls.p = _project({"margin": PRIOR_TT})
        cls.doc = cls.p.json("carryover")

    def test_both_years(self):
        rows = {r["year"]: r for r in self.doc["rows"]}
        self.assertEqual(rows[2024]["net_gain"], -0.81)
        self.assertEqual(rows[2024]["carryforward_balance"], 0.81)
        self.assertEqual((rows[2025]["net_gain"], rows[2025]["engine_net_gain"]), (0.81, 0.81))
        self.assertEqual(self.doc["final_carryforward"], 0.81)


if __name__ == "__main__":
    unittest.main()
