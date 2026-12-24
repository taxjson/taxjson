"""A [[distributions]] record-date count dates a split as the gains run
across accounts does (backlog TJ-6029; US-CORP-13): on the event's
earliest copy, another taxable account's here, the lots kept per
account. Margin buys 20 more between the two copies' dates: counted on
its own copy, those 20 were split too, and the basis adjustment was
sized on 70 shares where the lots held 50.

Made-up tickers and accounts; amounts under 1,000.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

MARGIN = ("BUYSELL 2024-10-01 09:30:00 ZZQ 40 USD 10 -400 0\n"
          "BUYSELL 2025-02-04 09:30:00 ZZQ 20 USD 5 -100 0\n"
          "SPLIT 2025-02-05 00:00:00 ZZQ ZZQ 2\n"
          "BUYSELL 2025-05-01 09:30:00 ZZQ -50 USD 6 300 0\n")
CASH = ("BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n"
        "SPLIT 2025-02-03 00:00:00 ZZQ ZZQ 2\n")
DIST = '[[distributions]]\nsymbol = "ZZQ"\nrecord_date = 2025-06-30\nper_share = 0.10\n'


class TestTheCountTakesTheEnginesSplitDate(unittest.TestCase):
    @rule(R.US_CORP_13)
    def test_another_taxable_accounts_earlier_copy(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, country="usa", accounts={"margin": "taxable", "cash": "taxable"},
                                   files={"margin/a.tt": MARGIN, "cash/c.tt": CASH})
            toml = Path(d, "taxjson.toml")
            toml.write_text(toml.read_text() + "\n" + DIST)
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(_readiness(d), {"complete": True, "issues": []})
            got = {}
            for acct in ("margin", "cash"):
                rows = json.loads(Path(d, "work", f"{acct}_base.json").read_text())["transactions"]
                (row,) = [r for r in rows if str(r.get("id", "")).startswith("DIST-")]
                got[acct] = (round(row["net_amount"], 2), row["description"].split(": ")[1])
            self.assertEqual(got, {"margin": (5.0, "50 sh x 0.1/sh per [[distributions]]"),
                                   "cash": (2.0, "20 sh x 0.1/sh per [[distributions]]")})
            lots = json.loads(Path(d, "work", "margin_gains_wash.json").read_text())["inventory"]
            self.assertEqual([(r["qty"], round(r["total_cost"], 2)) for r in lots], [(50.0, 255.0)])


    @rule(R.US_CORP_14)
    def test_a_merger_at_two_ratios_keeps_each_accounts_date(self):
        # Lots per account: each account's merger row applies to its own
        # lots, on its own date (no fold), so cash's 5 ZZQ bought after its
        # own rename row stay ZZQ and its ZZR count is 10, as its lots
        # (folded symbol-wide, cash's row would move to margin's date and
        # count 15).
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ 40 USD 10 -400 0\n"
                  "BUYSELL 2025-02-04 09:30:00 ZZQ 20 USD 5 -100 0\n"
                  "SPLIT 2025-02-05 00:00:00 ZZQ ZZR 1.05\n")
        cash = ("BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n"
                "SPLIT 2025-02-03 00:00:00 ZZQ ZZR 1\n"
                "BUYSELL 2025-02-04 09:30:00 ZZQ 5 USD 5 -25 0\n")
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, country="usa", accounts={"margin": "taxable", "cash": "taxable"},
                                   files={"margin/a.tt": margin, "cash/c.tt": cash})
            toml = Path(d, "taxjson.toml")
            toml.write_text(toml.read_text() + "\n" + DIST.replace('"ZZQ"', '"ZZR"'))
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(_readiness(d), {"complete": True, "issues": []})
            rows = json.loads(Path(d, "work", "cash_base.json").read_text())["transactions"]
            self.assertEqual([round(r["net_amount"], 2) for r in rows
                              if str(r.get("id", "")).startswith("DIST-")], [1.0])
            lots = json.loads(Path(d, "work", "cash_gains_wash.json").read_text())["inventory"]
            self.assertEqual(sorted((r["symbol"], r["qty"]) for r in lots), [("ZZQ", 5.0), ("ZZR", 10.0)])

    @rule(R.US_CORP_13)
    def test_a_split_only_another_account_reports(self):
        # cash's export has no split of ZZQ, margin's has: the gains run
        # splits cash's lots too (20), and so does the count, its split at
        # the moment the run applies it (it walked cash's own rows: "10 sh",
        # 1.00, and a warning named the split: backlog TJ-6058).
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ 40 USD 10 -400 0\n"
                  "SPLIT 2025-02-05 20:25:00 ZZQ ZZQ 2\n")
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, country="usa", accounts={"margin": "taxable", "cash": "taxable"},
                                   files={"margin/a.tt": margin,
                                          "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n"})
            toml = Path(d, "taxjson.toml")
            toml.write_text(toml.read_text() + "\n" + DIST)
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(_readiness(d), {"complete": True, "issues": []})
            rows = json.loads(Path(d, "work", "cash_base.json").read_text())["transactions"]
            (row,) = [r for r in rows if str(r.get("id", "")).startswith("DIST-")]
            self.assertEqual((round(row["net_amount"], 2), row["description"].split(": ")[1]),
                             (2.0, "20 sh x 0.1/sh per [[distributions]]"))
            lots = json.loads(Path(d, "work", "cash_gains_wash.json").read_text())["inventory"]
            self.assertEqual([(r["qty"], round(r["total_cost"], 2)) for r in lots], [(20.0, 102.0)])
            self.assertNotIn("count leaves out", out + err)

    @rule(R.US_CORP_13, R.US_DIST_01)
    def test_a_split_only_a_registered_account_reports(self):
        # Only the IRA's export has the split: the US engine applies it to
        # margin's lots too (10 x 2 - 4 = 16, the sale after the split),
        # and so does the count (it walked margin's own rows: "6 sh",
        # 0.60; backlog TJ-6058).
        margin = ("BUYSELL 2024-10-01 09:30:00 SYN 10 USD 10 -100 0\n"
                  "BUYSELL 2025-03-03 09:30:00 SYN -4 USD 12 48 0\n")
        ira = ("BUYSELL 2024-10-01 09:30:00 SYN 12 USD 10 -120 0\n"
               "SPLIT 2025-02-05 20:25:00 SYN SYN 2\n")
        with tempfile.TemporaryDirectory() as d:
            console = _ira_project(d, margin, ira)
            # 80.00 of cost left after the sale, plus the 1.60 (it was 80.60)
            self.assertEqual(_margin(d), ((1.6, "16 sh"), [(16.0, 81.6)]))
            self.assertNotIn("count leaves out", console)


    @rule(R.US_CORP_13)
    def test_an_account_that_sold_its_unsplit_count(self):
        # cash sells its 10 after margin's split, which cash's export lacks:
        # the lots across accounts hold cash's other 10, and so did the
        # count ("10 sh", 1.00), but cash's own pass holds none: the row was
        # an "unapplied basis adjustment ... NOT applied" there. No row: the
        # warning names the split and the line to add; with that line, the
        # row stands (backlog TJ-6058).
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ 40 USD 10 -400 0\n"
                  "SPLIT 2025-02-05 20:25:00 ZZQ ZZQ 2\n")
        line = "SPLIT 2025-02-05 20:25:00 ZZQ ZZQ 2\n"
        for added, want in (("", []), (line, [(1.0, "10 sh x 0.1/sh per [[distributions]]")])):
            cash = ("BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n" + added
                    + "BUYSELL 2025-03-03 09:30:00 ZZQ -10 USD 6 60 0\n")
            with self.subTest(added=added), tempfile.TemporaryDirectory() as d:
                accounts_files_project(d, country="usa", accounts={"margin": "taxable", "cash": "taxable"},
                                       files={"margin/a.tt": margin, "cash/c.tt": cash})
                toml = Path(d, "taxjson.toml")
                toml.write_text(toml.read_text() + "\n" + DIST)
                code, out, err = inproc(d, "run", "--no-input")
                self.assertEqual(code, 0, (out + err)[-2000:])
                self.assertEqual(_readiness(d), {"complete": True, "issues": []})
                rows = json.loads(Path(d, "work", "cash_base.json").read_text())["transactions"]
                self.assertEqual([(round(r["net_amount"], 2), r["description"].split(": ")[1])
                                  for r in rows if str(r.get("id", "")).startswith("DIST-")], want)
                sums = "".join(p.read_text() for p in Path(d, "reports").glob("*.sum"))
                self.assertNotIn("unapplied basis adjustment", out + err + sums)
                said = ("add it to cash's inputs as a .tt line at margin's date and time: "
                        + line.strip())
                self.assertEqual(said in out + err, not added, out + err)

    @rule(R.US_CORP_13, R.US_DIST_01)
    def test_a_registered_split_after_which_the_account_sold_its_unsplit_count(self):
        # Only the IRA's export has the split; margin sells its 10 after
        # it: the lots hold margin's other 10, its own pass none (the row
        # was not applied there). No row, and the line to add.
        margin = ("BUYSELL 2024-10-01 09:30:00 SYN 10 USD 10 -100 0\n"
                  "BUYSELL 2025-03-03 09:30:00 SYN -10 USD 12 120 0\n")
        ira = ("BUYSELL 2024-10-01 09:30:00 SYN 12 USD 10 -120 0\n"
               "SPLIT 2025-02-05 20:25:00 SYN SYN 2\n")
        with tempfile.TemporaryDirectory() as d:
            console = _ira_project(d, margin, ira)
            rows = json.loads(Path(d, "work", "margin_base.json").read_text())["transactions"]
            self.assertEqual([r for r in rows if str(r.get("id", "")).startswith("DIST-")], [])
            self.assertIn("margin's count leaves out ira's x2 split of 2025-02-05", console)
            self.assertIn("add it to margin's inputs as a .tt line at ira's date and time: "
                          "SPLIT 2025-02-05 20:25:00 SYN SYN 2", console)
            sums = "".join(p.read_text() for p in Path(d, "reports").glob("*.sum"))
            self.assertNotIn("unapplied basis adjustment", console + sums)


def _ira_project(d, margin, ira, accounts=None):
    """A US project at `d`: `margin` taxable and, with `ira`, a registered
    IRA, and the [[distributions]] entry on SYN; `tjs run --no-input`'s
    console."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    files = {"margin/a.tt": margin, **({"ira/b.tt": ira} if ira else {})}
    accounts_files_project(d, country="usa", files=files, accounts=accounts or (
        {"margin": "taxable", "ira": "sheltered"} if ira else {"margin": "taxable"}))
    toml = Path(d, "taxjson.toml")
    toml.write_text(toml.read_text() + "\n" + DIST.replace('"ZZQ"', '"SYN"'))
    code, out, err = inproc(d, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    assert _readiness(d) == {"complete": True, "issues": []}, _readiness(d)
    return out + err


def _readiness(root):
    """`tjs sum --json`'s readiness: after a full run, no row of the count
    left where an account's own pass cannot place it (backlog TJ-6058)."""
    from _support.cli_inproc import inproc
    code, out, err = inproc(root, "sum", "--json")
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)["readiness"]


def _margin(d):
    """margin's ADJUST (amount, "N sh") and its lots (qty, cost) of SYN."""
    rows = json.loads(Path(d, "work", "margin_base.json").read_text())["transactions"]
    (row,) = [r for r in rows if str(r.get("id", "")).startswith("DIST-")]
    lots = json.loads(Path(d, "work", "margin_gains_wash.json").read_text())["inventory"]
    return ((round(row["net_amount"], 2), row["description"].split(": ")[1].split(" x ")[0]),
            [(r["qty"], round(r["total_cost"], 2)) for r in lots if r["symbol"] == "SYN"])


class TestTheCountTakesTheDayByTheClock(unittest.TestCase):
    """The US engine takes a day by the clock (US-DATE-13): a split stamped
    20:25 (IB's evening batch) scales that morning's buy. The count put
    every split before the day's trades, as Canada's walk does (CA-DATE-14):
    50 shares where the lots held 70 (backlog TJ-6029)."""

    @rule(R.US_DATE_13)
    def test_an_evening_split_and_a_morning_buy_of_one_account(self):
        margin = ("BUYSELL 2024-10-01 09:30:00 SYN 40 USD 10 -400 0\n"
                  "BUYSELL 2025-02-05 09:30:00 SYN 20 USD 5 -100 0\n"
                  "SPLIT 2025-02-05 20:25:00 SYN SYN 2\n"
                  "BUYSELL 2025-05-01 09:30:00 SYN -50 USD 6 300 0\n")
        with tempfile.TemporaryDirectory() as d:
            _ira_project(d, margin, None)
            # (40 + 20) x 2 - 50 = 70 (it was 40 x 2 + 20 - 50 = 50)
            self.assertEqual(_margin(d), ((7.0, "70 sh"), [(70.0, 257.0)]))

    @rule(R.US_CORP_13)
    def test_an_iras_earlier_copy(self):
        # The IRA's copy, 2025-02-03, dates the event: margin's 20 bought on
        # 2025-02-04 are post-split (it counted them split: 70).
        ira = ("BUYSELL 2024-10-01 09:30:00 SYN 12 USD 10 -120 0\n"
               "SPLIT 2025-02-03 00:00:00 SYN SYN 2\n")
        with tempfile.TemporaryDirectory() as d:
            _ira_project(d, MARGIN.replace("ZZQ", "SYN"), ira)
            self.assertEqual(_margin(d), ((5.0, "50 sh"), [(50.0, 255.0)]))

    @rule(R.US_CORP_13)
    def test_an_iras_earlier_copy_stamped_in_the_evening(self):
        # The IRA's copy, 2025-02-03 20:25, dates the event; margin's buy
        # that morning (a .tt line: settled the day it traded) is before it.
        margin = ("BUYSELL 2024-10-01 09:30:00 SYN 40 USD 10 -400 0\n"
                  "BUYSELL 2025-02-03 09:30:00 SYN 20 USD 5 -100 0\n"
                  "SPLIT 2025-02-05 20:25:00 SYN SYN 2\n"
                  "BUYSELL 2025-05-01 09:30:00 SYN -50 USD 6 300 0\n")
        ira = ("BUYSELL 2024-10-01 09:30:00 SYN 12 USD 10 -120 0\n"
               "SPLIT 2025-02-03 20:25:00 SYN SYN 2\n")
        with tempfile.TemporaryDirectory() as d:
            _ira_project(d, margin, ira)
            # 70 as the lots hold them (dated on the IRA's day but taken
            # before that morning's buy, it counted 50)
            self.assertEqual(_margin(d), ((7.0, "70 sh"), [(70.0, 257.0)]))

    @rule(R.US_CORP_13)
    def test_the_moment_the_engine_applies_the_split_at(self):
        # margin buys 40, then 20 at 09:30 on 2025-02-03, the day of the
        # IRA's copy; its own copy is dated 2025-02-05. The count on the
        # record date (no sale) as the lots hold it: the split at the IRA's
        # copy's moment, before the buy (00:00) or after it (20:25),
        # whatever margin's own copy's stamp.
        from taxjson.bin import taxjson_apply_distributions as AD

        def row(i, day, qty, account="margin", tm="09:30:00"):
            return {"id": f"r{i}-{account}", "action": "BUYSELL", "date": day,
                    "date_settle": day, "time": tm, "symbol": "SYN", "quantity": qty,
                    "price": 10.0, "net_amount": -10.0 * qty, "currency": "USD",
                    "account": account}

        def split(day, tm, account):
            return {"id": f"s-{account}", "action": "SPLIT", "date": day,
                    "date_settle": day, "time": tm, "symbol": "SYN", "symbol_new": "SYN",
                    "quantity": 2.0, "price": 0.0, "net_amount": 0.0, "currency": "USD",
                    "account": account}
        for own_at, ira_at, held in (("00:00:00", "00:00:00", 100), ("20:25:00", "00:00:00", 100),
                                     ("20:25:00", "20:25:00", 120), ("00:00:00", "20:25:00", 120)):
            own = [row(1, "2024-10-01", 40), row(2, "2025-02-03", 20),
                   split("2025-02-05", own_at, "margin")]
            ira = [row(3, "2024-10-01", 12, "ira"), split("2025-02-03", ira_at, "ira")]
            with self.subTest(own=own_at, ira=ira_at), \
                    contextlib.redirect_stderr(io.StringIO()):
                doc, _n = AD.apply_distributions(
                    {"transactions": own}, [("SYN", "2025-06-30", 0.10)], "margin",
                    country="usa", beside=AD.Beside([], ira, per_account_basis=True))
                (adj,) = [t for t in doc["transactions"] if t["action"] == "ADJUST"]
                self.assertIn(f": {held} sh x 0.1/sh", adj["description"])


    @rule(R.US_DATE_13)
    def test_a_purchase_executed_before_the_split_settling_on_its_day(self):
        # Traded 2025-02-03 15:00, settled 2025-02-05; the split stamped
        # 09:00 on 2025-02-05: executed before it, so split (the lots
        # hold 120), though its settlement is stamped later that day.
        from taxjson.bin import taxjson_apply_distributions as AD
        base = {"symbol": "SYN", "currency": "USD", "account": "margin", "price": 10.0}
        own = [dict(base, id="b1", action="BUYSELL", date="2024-10-01", date_settle="2024-10-02",
                    time="09:30:00", quantity=40.0, net_amount=-400.0),
               dict(base, id="b2", action="BUYSELL", date="2025-02-03", date_settle="2025-02-05",
                    time="15:00:00", quantity=20.0, net_amount=-200.0),
               dict(base, id="s1", action="SPLIT", date="2025-02-05", date_settle="2025-02-05",
                    time="09:00:00", symbol_new="SYN", quantity=2.0, price=0.0, net_amount=0.0)]
        with contextlib.redirect_stderr(io.StringIO()):
            doc, _n = AD.apply_distributions({"transactions": own}, [("SYN", "2025-06-30", 0.10)],
                                             "margin", country="usa")
        (adj,) = [t for t in doc["transactions"] if t["action"] == "ADJUST"]
        self.assertIn(": 120 sh x 0.1/sh", adj["description"])


if __name__ == "__main__":
    unittest.main()
