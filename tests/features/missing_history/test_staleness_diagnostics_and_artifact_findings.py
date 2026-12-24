"""Planning medium round (2026-09 audit): staleness, diagnostics and
artifact findings.

  R1-251  a sheltered --account rerun makes the wash-adjusted numbers
          stale: sum/form-export warn, close-year refuses
  R1-324  a configured holdings file that is missing keeps the checklist
          sanity step at attention
  R1-336  taxjson-missing-history gives no all-clear when an input failed
  S047-18 find-missing-history names configured accounts with no book
  S029-16 taxjson-diff compares manual_reporting_required rows
  S030-08 holdings TOML states cost_per_share is per contract for options
  R1-208  the .sum TOTAL PROCEEDS/COST say they are the engine convention
  R1-310  sum-income year filter, withholding and grand total pinned
  S022-00 / S041-14  account names that shadow artifact suffixes refused
  S037-23 `tjs gains` names an account with no native gains
  S044-21 list --date says its ACB is per-account

All data is synthetic.

Formerly: test_fixm_planning_misc
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from tax_rules import rule
from taxjson.rules import ids as R
from _run_patch import patch_run
from taxjson.cli.checklist_run import default_run_sub
import _paths
from _support.cli_inproc import inproc

REPO_ROOT = _paths.REPO


def _cli(root, *args):
    return subprocess.run(
        [sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", str(root),
         *args], cwd=REPO_ROOT, capture_output=True, text=True,
        stdin=subprocess.DEVNULL)


def _config(year, accounts, extra=""):
    t = (f'[settings]\nyear = {year}\ncountry = "canada"\n'
         f'base_currency = "CAD"\nsource_currencies = []\n')
    for n, ty in accounts:
        t += f'[accounts.{n}]\ntype = "{ty}"\n'
    return t + extra


def _project(tmp, accounts, tts, year=2024, extra=""):
    root = Path(tmp)
    (root / "taxjson.toml").write_text(_config(year, accounts, extra))
    for acct, text in tts.items():
        d = root / "inputs" / acct
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{acct}.tt").write_text(text)
    return root


def _age(path, seconds=30):
    t = time.time() - seconds
    os.utime(path, (t, t))


# ---------------------------------------------------------------- R1-251
class TestShelteredRerunStaleness(unittest.TestCase):
    MARGIN = ("BUYSELL 2024-06-10 10:00:00 XYZ.TO 200 CAD 10.00 -2000.00 0.00\n"
              "BUYSELL 2024-09-10 10:00:00 XYZ.TO -200 CAD 8.00 1600.00 0.00\n")
    TFSA = "BUYSELL 2024-01-10 10:00:00 QQQ.TO 10 CAD 10.00 -100.00 0.00\n"

    def test_sum_and_close_year_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp, [("margin", "taxable"), ("tfsa", "sheltered")],
                            {"margin": self.MARGIN, "tfsa": self.TFSA})
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            work = root / "work"
            s0 = _cli(root, "sum", "--json")
            self.assertNotIn("stale", s0.stderr)
            for f in work.iterdir():
                _age(f)
            # A TFSA buy inside the margin loss window, then a
            # sheltered-only rerun: the blended wash pass is skipped.
            with open(root / "inputs" / "tfsa" / "tfsa.tt", "a") as fh:
                fh.write("BUYSELL 2024-09-20 10:00:00 XYZ.TO 100 CAD 8.00 "
                         "-800.00 0.00\n")
            r = _cli(root, "run", "--account", "tfsa", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            # The wash file is stale for the sheltered book that run rebuilt.
            from taxjson.lib.report_model import stale_wash_inputs
            self.assertIn("sheltered_base.json",
                          stale_wash_inputs(work / "margin_gains_wash.json"))
            s = _cli(root, "sum", "--json")
            # sum refuses such books, as the filing commands do (TJ-4347):
            # the refusal names the change and the run it asks for, and the
            # gains files' resolver says no line of its own above it (TJ-6003).
            self.assertEqual(s.returncode, 1, s.stdout)
            self.assertEqual(s.stdout, "")
            self.assertIn("inputs/tfsa/tfsa.tt", s.stderr)
            self.assertIn("did not finish a full run", s.stderr)
            self.assertIn("`tjs run`", s.stderr)
            self.assertNotIn("wash-adjusted numbers are stale", s.stderr)
            f = _cli(root, "form-export")
            self.assertEqual((f.returncode, f.stderr.replace("form-export", "sum")),
                             (1, s.stderr))
            c = _cli(root, "close-year", "--yes")
            self.assertNotEqual(c.returncode, 0, c.stdout)
            # Either guard may fire first: the run-state check (inputs
            # changed since the last full run) or the STALE wash check.
            self.assertRegex(c.stderr, r"STALE|not the clean result")
            self.assertFalse((root / "filed" / "2024.json").exists())


# --------------------------------------------------------- R1-324 sanity
class TestSanityMissingHoldingsFile(unittest.TestCase):
    def _root(self, tmp):
        from _support.filing_sanity import _gains, _holdings_toml
        root = Path(tmp)
        (root / "taxjson.toml").write_text(
            _config(2026, [("margin", "taxable"), ("rrsp", "sheltered")])
            .replace('[accounts.margin]\ntype = "taxable"\n',
                     '[accounts.margin]\ntype = "taxable"\n'
                     'holdings = ["ext/gone.toml"]\n')
            .replace('[accounts.rrsp]\ntype = "sheltered"\n',
                     '[accounts.rrsp]\ntype = "sheltered"\n'
                     'holdings = ["ext/r.toml"]\n'))
        # margin books a position the broker does not hold.
        _gains(root, "margin", {"FFN.TO": 500})
        _gains(root, "rrsp", {"XIU.TO": 40})
        (root / "ext").mkdir()
        _holdings_toml(root / "ext" / "r.toml", "R1", {"XIU.TO": 40})
        return root

    def test_text_says_incomplete_and_checklist_attention(self):
        from taxjson.lib import checklist as cl
        from datetime import date
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            r = _cli(root, "sanity")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("INCOMPLETE", r.stdout)
            self.assertNotIn("in every group.", r.stdout)
            j = _cli(root, "sanity", "--json")
            self.assertFalse(json.loads(j.stdout)["complete"])
            import tomllib
            cfg = tomllib.loads((root / "taxjson.toml").read_text())
            ctx = cl.Ctx(root=root, cfg=cfg, year=2026,
                         today=date(2026, 9, 29),
                         run_sub=default_run_sub(root))
            res = cl.d_sanity(ctx)
        self.assertEqual(res.status, "attention", res.detail)
        self.assertIn("not checked", res.detail)


# ------------------------------------------- R1-336 / S047-18 missing-history
class TestMissingHistoryIncomplete(unittest.TestCase):
    CASH = ("BUYSELL 2025-02-03 10:00:00 AAA.TO 10 CAD 10.00 -100.00 0.00\n"
            "BUYSELL 2025-04-01 10:00:00 DDD.TO -10 CAD 10.00 100.00 0.00\n")
    MARGIN = "BUYSELL 2025-02-03 10:00:00 BBB.TO 10 CAD 10.00 -100.00 0.00\n"

    def _built(self, tmp):
        root = _project(tmp, [("margin", "taxable"), ("cash", "taxable")],
                        {"margin": self.MARGIN, "cash": self.CASH},
                        year=2025)
        r = _cli(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return root

    def test_intact_books_report_the_short(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._built(tmp)
            r = _cli(root, "find-missing-history")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DDD.TO", r.stdout)

    def test_corrupt_book_is_not_an_all_clear(self):
        from taxjson.lib import checklist as cl
        from datetime import date
        with tempfile.TemporaryDirectory() as tmp:
            root = self._built(tmp)
            p = root / "work" / "cash_base.json"
            p.write_text(p.read_text()[: len(p.read_text()) // 2])
            r = _cli(root, "find-missing-history")
            import tomllib
            ctx = cl.Ctx(root=root,
                         cfg=tomllib.loads((root / "taxjson.toml").read_text()),
                         year=2025, today=date(2026, 9, 29),
                         run_sub=default_run_sub(root))
            res = cl.d_missing_history(ctx)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("INCOMPLETE", r.stdout)
        self.assertNotIn("no negative holdings", r.stdout)
        self.assertNotEqual(res.status, "done", res.detail)

    def test_configured_account_without_book_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._built(tmp)
            (root / "work" / "cash_base.json").unlink()
            r = _cli(root, "find-missing-history")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("account cash", r.stdout)
        self.assertIn("cash_base.json", r.stderr)

    def test_direct_tool_bad_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._built(tmp)
            r = subprocess.run(
                [sys.executable, "-m", "taxjson.bin.taxjson_missing_history",
                 str(root / "work" / "margin_base.json"),
                 str(root / "work" / "nope_base.json")],
                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("INCOMPLETE", r.stdout)


# ------------------------------------------------------------ S029-16 diff
class TestDiffManualReporting(unittest.TestCase):
    ROW = {"account": "margin", "date": "2025-01-10", "symbol": "ZZZ.TO",
           "qty": 10.0, "proceeds": 500.0, "raw_gain": 500.0}
    KEEP = {"account": "margin", "date": "2025-03-10", "symbol": "AAA.TO",
            "qty": 10.0, "proceeds": 250.0, "gain": 50.0}

    def _diff(self, a, b):
        with tempfile.TemporaryDirectory() as tmp:
            pa, pb = Path(tmp) / "a.json", Path(tmp) / "b.json"
            pa.write_text(json.dumps(a))
            pb.write_text(json.dumps(b))
            return subprocess.run(
                [sys.executable, "-m", "taxjson.bin.taxjson_diff",
                 "--no-color", str(pa), str(pb)],
                cwd=REPO_ROOT, capture_output=True, text=True)

    def test_added_and_modified_manual_rows(self):
        run1 = {"transactions": [self.KEEP],
                "manual_reporting_required": [self.ROW]}
        second = {**self.ROW, "date": "2025-02-10", "qty": 5.0,
                  "proceeds": 300.0}
        run2 = {"transactions": [self.KEEP],
                "manual_reporting_required": [self.ROW, second]}
        r = self._diff(run1, run2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 added", r.stdout)
        self.assertIn("[manual_reporting_required]", r.stdout)
        run3 = {"transactions": [self.KEEP],
                "manual_reporting_required": [{**self.ROW,
                                               "proceeds": 600.0}]}
        r = self._diff(run1, run3)
        self.assertIn("1 modified", r.stdout)
        self.assertIn("proceeds", r.stdout)


# --------------------------------------------------------- S030-08 TOML
class TestHoldingsTomlOptionUnits(unittest.TestCase):
    def test_option_cost_per_share_unit_is_stated(self):
        import tomllib
        tt = ("BUYSELL 2026-03-02 10:00:00 QZY270618C00045000.TO 2 CAD 5.00 "
              "-1001.30 1.30\n"
              "BUYSELL 2026-03-09 10:00:00 QZY270618C00045000.TO -1 CAD 4.00 "
              "399.35 0.65\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp, [("margin", "taxable")], {"margin": tt},
                            year=2026)
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            text = (root / "reports" / "margin_holdings.toml").read_text()
        doc = tomllib.loads(text)
        h = [x for x in doc["holding"] if x["asset_type"] == "option"][0]
        # Unchanged value convention (shared with the broker files):
        # total_cost / quantity.
        self.assertAlmostEqual(h["cost_per_share"],
                               h["total_cost"] / h["quantity"], places=4)
        self.assertIn("per CONTRACT", text)
        self.assertIn("contract_multiplier", text)


# ------------------------------------------------------ R1-208 .sum label
class TestSumTotalsConvention(unittest.TestCase):
    def test_short_round_trip_totals_are_labelled(self):
        tt = ("BUYSELL 2025-02-03 10:00:00 LNG.TO 100 CAD 10.00 -1000.00 0.00\n"
              "BUYSELL 2025-03-03 10:00:00 LNG.TO -100 CAD 12.00 1200.00 0.00\n"
              "BUYSELL 2025-04-01 10:00:00 SHT.TO -100 CAD 50.00 5000.00 0.00\n"
              "BUYSELL 2025-05-01 10:00:00 SHT.TO 100 CAD 40.00 -4000.00 0.00\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp, [("margin", "taxable")], {"margin": tt},
                            year=2025)
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            text = (root / "reports" / "margin.sum").read_text()
        i = text.index("TOTAL PROCEEDS:")
        self.assertIn("tjs form-export", text[i:i + 400])


# ------------------------------------------------- R1-310 sum-income pins
@rule(R.CA_INC_05, R.CA_INC_DATE_DIV)
@rule(R.US_INC_03, R.US_INC_DATE_DIV)
class TestSumIncomeYearPin(unittest.TestCase):
    """A multi-year base book (as `tjs run` passes it) summarised for
    one year: the year filter, the withholding subtraction and the
    interest in the grand total are each pinned."""
    ROWS = [
        # other years: must be ignored
        {"action": "DIVIDEND", "date": "2024-06-01", "symbol": "AAA.TO",
         "currency": "CAD", "gross_amount": 1000.0, "net_amount": 1000.0},
        {"action": "DIVIDEND", "date": "2026-02-01", "symbol": "AAA.TO",
         "currency": "CAD", "gross_amount": 2000.0, "net_amount": 2000.0},
        {"action": "INTEREST", "date": "2026-02-01", "symbol": "CASH",
         "currency": "CAD", "net_amount": 500.0},
        # 2025
        {"action": "DIVIDEND", "date": "2025-03-01", "symbol": "AAA.TO",
         "currency": "CAD", "gross_amount": 100.0, "net_amount": 100.0},
        {"action": "DIVIDEND", "date": "2025-06-01", "symbol": "BBB.TO",
         "currency": "CAD", "gross_amount": 40.0, "net_amount": 40.0},
        {"action": "TAX", "date": "2025-06-01", "symbol": "BBB.TO",
         "currency": "CAD", "net_amount": 6.0},
        {"action": "DIVIDEND_IN_LIEU", "date": "2025-07-01",
         "symbol": "BBB.TO", "currency": "CAD", "gross_amount": 5.0,
         "net_amount": 5.0},
        {"action": "INTEREST", "date": "2025-12-31", "symbol": "CASH",
         "currency": "CAD", "net_amount": 10.0},
    ]

    def test_library(self):
        from taxjson.lib.income_summary import summarize_income
        from taxjson.bin.taxjson_sum_income import format_report
        data = summarize_income(self.ROWS, target_year=2025)
        st = data["ticker_stats"]
        self.assertAlmostEqual(st["AAA.TO"]["CAD"]["div"], 100.0)
        self.assertAlmostEqual(st["BBB.TO"]["CAD"]["tax"], 6.0)
        self.assertAlmostEqual(data["interest_totals"]["CAD"], 10.0)
        text = format_report(data)
        self._check_text(text)

    def _check_text(self, text):
        lines = {ln.split()[0] + (" " + ln.split()[1] if ln.startswith(("CASH", "TOTAL")) else ""): ln
                 for ln in text.splitlines() if ln.strip() and not ln.startswith("-")}
        nums = lambda ln: [float(x.replace(",", "")) for x in ln.split()  # noqa: E731
                           if x.replace(",", "").replace(".", "").lstrip("-").isdigit()]
        self.assertEqual(nums(lines["AAA.TO"]), [100.0, 0.0, 0.0, 100.0])
        # net = div + pil - tax = 40 + 5 - 6
        self.assertEqual(nums(lines["BBB.TO"]), [40.0, 5.0, 6.0, 39.0])
        self.assertEqual(nums(lines["SUBTOTAL"]), [140.0, 5.0, 6.0, 139.0])
        self.assertEqual(nums(lines["CASH INTEREST"]), [10.0])
        self.assertEqual(nums(lines["TOTAL NET"]), [149.0])

    def test_cli_as_run_invokes_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "margin_base.json"
            p.write_text(json.dumps({"transactions": self.ROWS}))
            r = subprocess.run(
                [sys.executable, "-m", "taxjson.bin.taxjson_sum_income",
                 "--year", "2025", str(p)],
                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self._check_text(r.stdout)


# --------------------------------------------- S022-00 / S041-14 names
class TestReservedAccountNames(unittest.TestCase):
    def test_suffix_names_refused_by_every_reader(self):
        for name in ("cb_raw", "margin_raw", "x_base", "y_gains", "sheltered"):
            with tempfile.TemporaryDirectory() as tmp:
                root = _project(tmp, [("margin", "taxable"),
                                      (name, "taxable")], {})
                (root / "work").mkdir()
                (root / "work" / "margin_gains.json").write_text(json.dumps(
                    {"summary": {"year": 2024}, "transactions": [],
                     "inventory": []}))
                for cmd in (("run", "--no-input"), ("sum",), ("gains",)):
                    r = _cli(root, *cmd)
                    self.assertNotEqual(r.returncode, 0, (name, cmd))
                    self.assertIn(name, r.stderr)

    def test_ordinary_names_still_accepted(self):
        from taxjson.lib.config_check import account_name_problem
        for name in ("margin", "margin2", "rrsp_raw2", "tfsa-base",
                     "margin_us", "ib_rawdata"):
            self.assertEqual(account_name_problem(name), "", name)


# ------------------------------------------------- S037-23 native gains
class TestGainsNamesSkippedRawStage(unittest.TestCase):
    TT = ("BUYSELL 2025-03-03 10:00:00 XIU.TO 100 CAD 30.00 -3000.00 0.00\n"
          "BUYSELL 2025-04-03 10:00:00 XIU.TO -100 CAD 35.00 3500.00 0.00\n")

    def test_skip_removes_stale_native_books_and_gains_says_so(self):
        from taxjson.pipeline import inputs as pipeline_inputs
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp, [("margin", "taxable"),
                                  ("tfsa", "sheltered")],
                            {"margin": self.TT, "tfsa": self.TT}, year=2025)
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertTrue((root / "work" / "margin_raw_gains.json").exists())
            # Second run: margin's raw merge now pools two currencies
            # (a cross-currency rollover rename) — the raw stage skips.
            real = pipeline_inputs._raw_mixed_currency_symbols
            with patch_run("_raw_mixed_currency_symbols",
                           side_effect=lambda p: (["SSL.TO"]
                                                  if p.name == "margin_raw.json"
                                                  else real(p))):
                code, _out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            self.assertFalse((root / "work" / "margin_raw_gains.json").exists())
            g = _cli(root, "gains", "2025")
            self.assertEqual(g.returncode, 0, g.stderr)
            self.assertIn("'margin' has no native gains", g.stderr)
            g1 = _cli(root, "gains", "2025", "margin")
            self.assertNotEqual(g1.returncode, 0)
            self.assertIn("rerunning will not create them", g1.stderr)


# ------------------------------------------------- S044-21 list --date
@rule(R.CA_ACB_01)
class TestListAsOfSaysPerAccount(unittest.TestCase):
    def test_label_and_note_name_the_per_account_basis(self):
        a = "BUYSELL 2025-03-03 10:00:00 ZZZ.TO 100 CAD 30.00 -3000.00 0.00\n"
        b = "BUYSELL 2025-03-03 10:00:00 ZZZ.TO 100 CAD 10.00 -1000.00 0.00\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp, [("acctA", "taxable"), ("acctB", "taxable")],
                            {"acctA": a, "acctB": b}, year=2025)
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            j = _cli(root, "list", "--date", "2025-06-30", "--json")
            t = _cli(root, "list", "--date", "2025-06-30")
            h = _cli(root, "list", "--help")
        self.assertEqual(j.returncode, 0, j.stderr)
        # The run's own pass (backlog TJ-0417): each account's share of
        # the s.47 ACB, so no per-account label or note.
        doc = json.loads(j.stdout)
        self.assertNotIn("per-account", doc["basis"])
        self.assertEqual({r["account"]: r["cost"] for r in doc["rows"]},
                         {"acctA": 2000.0, "acctB": 2000.0})
        self.assertNotIn("s.47", t.stderr)
        self.assertNotIn("full ACB", h.stdout)


if __name__ == "__main__":
    unittest.main()
