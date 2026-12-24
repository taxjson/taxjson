"""`sum --json` and `form-export --json` carry one readiness record
(lib/readiness): `complete` and the open `issues` — the run state, the
sales left out of the totals, and the engine's conservation warnings
(the 2026-10 critique: plausible figures that leave something out must
say so where a reader of the JSON looks). Synthetic books only."""
import json
import tempfile
import unittest
from pathlib import Path

from _qa_project import project, tj
from _support.qt_trades import QT_HEAD, QT_ROWS

from taxjson.lib import readiness as RD
from taxjson.lib.run_problems import RunProblem


class TestBuild(unittest.TestCase):
    def test_complete_only_with_no_issue(self):
        self.assertEqual(RD.build(), {"complete": True, "issues": []})
        r = RD.build(run_state=[RunProblem("inputs-changed",
                                           "inputs changed since the last full run")],
                     unknown_cost=2, no_purchase=1,
                     conservation=["X.US pool is EMPTY but carries 5.00"])
        self.assertFalse(r["complete"])
        self.assertEqual([i["kind"] for i in r["issues"]],
                         ["run-state", "unknown-cost", "no-purchase",
                          "conservation"])
        self.assertEqual(r["issues"][1]["count"], 2)
        self.assertTrue(all(i.get("fix") for i in r["issues"]))

    def test_a_run_state_issue_names_its_problems_kind(self):
        # One vocabulary for the problem in one document: the issue's
        # `problem` is the run-state problem's kind, as `books_state.problems`
        # says it; a problem with no kind is refused (the second review of
        # TJ-5853).
        r = RD.build(run_state=[RunProblem("solver-not-converged", "the solver did not converge")])
        self.assertEqual([(i["kind"], i["problem"], i["detail"]) for i in r["issues"]],
                         [("run-state", "solver-not-converged", "the solver did not converge")])
        with self.assertRaises(TypeError):
            RD.build(run_state=["a text with no kind"])

    def test_conservation_lines_beside_the_gains_files(self):
        with tempfile.TemporaryDirectory() as td:
            w = Path(td)
            (w / "m_gains.json").write_text("{}")
            (w / "m_gains_wash.json").write_text("{}")
            (w / "m_gains.json.diag").write_text(
                "note: x\nwarning: conservation: X.US pool is EMPTY\n")
            # A wash file reads its account's pre-wash diag; each once.
            self.assertEqual(RD.conservation_lines(
                [w / "m_gains_wash.json", w / "m_gains.json"]),
                ["X.US pool is EMPTY"])


def _readiness(root, *cmd):
    return json.loads(tj(root, *cmd, "--json").stdout)["readiness"]


class TestCli(unittest.TestCase):
    def test_manual_covers_do_not_hide_other_unknown_cost_sales(self):
        """A partial C cover is one issue; an unrelated manual sale remains."""
        for country, currency in (("canada", "CAD"), ("usa", "USD")):
            with self.subTest(country=country), tempfile.TemporaryDirectory() as td:
                rows = (
                    "OPENING 2024-01-02 OTHER.US 2 cost=unknown\n"
                    f"BUYSELL 2024-02-02 10:00:00 SYN.US -2 {currency} 12 24 0 open_close=O\n"
                    f"BUYSELL 2024-02-05 10:00:00 SYN.US 3 {currency} 10 30 0 open_close=C\n"
                    f"BUYSELL 2024-03-04 10:00:00 OTHER.US -2 {currency} 15 30 0 open_close=C\n")
                root = project(td, "p", {"margin/trades.tt": rows}, country=country)
                tj(root, "run", "--no-input")
                for command in ("sum", "estimate", "form-export"):
                    with self.subTest(command=command):
                        options = ("--province", "ON") if country == "canada" and command == "estimate" else ()
                        readiness = _readiness(root, command, *options)
                        self.assertFalse(readiness["complete"])
                        self.assertEqual({issue["kind"]: issue["count"]
                                          for issue in readiness["issues"]},
                                         {"unknown-cost": 1, "unbacked-cover": 1})
                summary = json.loads(tj(root, "sum", "--json").stdout)
                self.assertEqual(summary["unknown_cost_routed"], 2)
                self.assertEqual(summary["totals"]["realized"], 4)

    def test_us_manual_cover_readiness_keeps_account_scope(self):
        """Another account's documented short cannot answer a C-only buy."""
        with tempfile.TemporaryDirectory() as td:
            cover = "BUYSELL 2024-02-05 10:00:00 SYN.US 1 USD 10 10 0 open_close=C\n"
            backed = "BUYSELL 2024-02-02 10:00:00 SYN.US -1 USD 12 12 0 open_close=O\n" + cover
            root = project(td, "p", {"margin/trades.tt": cover, "other/trades.tt": backed},
                           country="usa", extra_accounts='[accounts.other]\ntype = "taxable"\n')
            tj(root, "run", "--no-input")
            for scope in ((), ("margin",)):
                readiness = _readiness(root, "sum", *scope)
                self.assertEqual([(issue["kind"], issue["count"])
                                  for issue in readiness["issues"]], [("unbacked-cover", 1)])
            self.assertEqual(_readiness(root, "sum", "other"), {"complete": True, "issues": []})
            clean = project(td, "clean", {"margin/trades.tt": backed}, country="usa")
            tj(clean, "run", "--no-input")
            for command in ("sum", "estimate", "form-export"):
                self.assertEqual(_readiness(clean, command), {"complete": True, "issues": []})

    def test_clean_books_are_complete(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", {"margin/qt.csv": QT_ROWS})
            tj(root, "run", "--no-input")
            self.assertEqual(_readiness(root, "sum"),
                             {"complete": True, "issues": []})
            self.assertTrue(_readiness(root, "form-export")["complete"])

    def test_a_sale_with_no_purchase(self):
        rows = (QT_HEAD
                + "2024-03-01,2024-03-05,Sell,ZZQ,ZZQ CORP,-100,60.00,"
                  "6000.00,0,6000.00,USD,Trades,55500001,Margin\n")  # pii-ok
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", {"margin/qt.csv": rows})
            tj(root, "run", "--no-input", check=False)
            r = _readiness(root, "sum")
            self.assertFalse(r["complete"])
            self.assertTrue({"unknown-cost", "no-purchase"}
                            & {i["kind"] for i in r["issues"]}, r)

    def test_inputs_changed_since_the_run(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", {"margin/qt.csv": QT_ROWS})
            tj(root, "run", "--no-input")
            f = root / "inputs" / "margin" / "qt.csv"
            f.write_text(QT_ROWS
                         + "2024-06-03,2024-06-05,Buy,ZZQ,ZZQ CORP,10,50.00,"
                           "-500.00,0,-500.00,USD,Trades,55500001,"
                           "Margin\n")                           # pii-ok
            # form-export refuses books older than the inputs (TJ-4305),
            # and sum (TJ-4347: its readiness said run-state)
            for cmd in ("form-export", "sum"):
                r = tj(root, cmd, "--json", check=False)
                self.assertEqual(r.returncode, 1, cmd)
                self.assertEqual(r.stdout, "", cmd)
                self.assertIn("inputs changed since the last full run", r.stderr, cmd)

    def test_money_the_us_engine_leaves_out(self):
        """The US twin of audit #101: rows under 1e-8 units carrying
        money are a conservation issue, not silent dust."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "us"
            (root / "inputs" / "margin").mkdir(parents=True)
            (root / "taxjson.toml").write_text(
                '[settings]\nlocal_timezone = "America/New_York"\n'
                'year = 2025\ncountry = "usa"\nbase_currency = "USD"\n'
                'source_currencies = []\n'
                '[accounts.margin]\ntype = "taxable"\n')
            (root / "inputs" / "margin" / "t.tt").write_text(
                "BUYSELL 2025-01-02 09:30:00 SAMP.US 0.000000001 USD "
                "100000000000 100 0\n"
                "BUYSELL 2025-04-01 09:30:00 SAMP.US -0.000000001 USD "
                "200000000000 200 0\n")
            tj(root, "run", "--no-input")
            r = _readiness(root, "sum")
            self.assertFalse(r["complete"])
            (issue,) = [i for i in r["issues"] if i["kind"] == "conservation"]
            self.assertIn("SAMP.US 300.00", issue["detail"])
            out = tj(root, "sum")
            self.assertIn("conservation problem", out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
