"""A `[[distributions]]` record-date count on a ticker another account's
rename retired (US-CORP-13: one rename applies to every account's lots).
margin holds 30 ZZQ; only cash's export has the rename ZZQ -> ZZR (x2),
which the pass across accounts applies to margin's lots (60 ZZR). margin's
count, on its own rows, puts its row on ZZQ, where that pass holds no lot:
"unapplied basis adjustment: ZZQ ADJUST of +3.00 ... (the position was
closed)" there, in the console from the pass that is filed and the books
not ready: readiness reads that pass's line as a conservation issue
(backlog TJ-6086, TJ-6125; the console was silent and the books ready
before). With the line the warning gives, "60 sh" on ZZR, applied and
ready. Where the pass applies the rename after the record date, every
row is placed there; the own pass of the account whose rename comes
before the record date leaves its row unapplied, which moves no filed
figure: an advisory naming that account's own report, the books ready
(TJ-6125's review: an issue asked to re-date a row dated right, or add
by hand an adjustment the filed figures hold).

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

DIST = '[[distributions]]\nsymbol = "ZZQ"\nrecord_date = 2025-06-30\nper_share = 0.10\n'
MARGIN = "BUYSELL 2024-10-01 09:30:00 ZZQ 30 USD 10 -300 0\n"
CASH = ("BUYSELL 2024-10-01 09:30:00 ZZQ 10 USD 10 -100 0\n"
        "SPLIT 2025-02-02 00:00:00 ZZQ ZZR 2\n")
LINE = "SPLIT 2025-02-02 00:00:00 ZZQ ZZR 2\n"


def _run(d, accounts, files, dist):
    """`tjs run --no-input` on a made-up US project: its console."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    accounts_files_project(d, country="usa", accounts=accounts, files=files)
    toml = Path(d, "taxjson.toml")
    toml.write_text(toml.read_text() + "\n" + dist)
    code, out, err = inproc(d, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    return out + err


def _rows(d, account):
    rows = json.loads(Path(d, "work", f"{account}_base.json").read_text())["transactions"]
    return [(round(r["net_amount"], 2), r["description"].split(": ")[1])
            for r in rows if str(r.get("id", "")).startswith("DIST-")]


def _lots(d):
    doc = json.loads(Path(d, "work", ".blend_gains_wash.json").read_text())
    return [(r["symbol"], r["qty"], round(r["total_cost"], 2)) for r in doc["inventory"]]


def _readiness(d):
    from _support.cli_inproc import inproc
    code, out, err = inproc(d, "sum", "--json")
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)["readiness"]


def _issues(d):
    """The readiness: (complete, each issue's detail up to the line it
    quotes); every issue a conservation one, and no advisory of a row
    the engine did not apply."""
    r = _readiness(d)
    assert all(i["kind"] == "conservation" for i in r["issues"]), r
    assert not [a for a in r.get("advisories") or [] if a["kind"] == "unapplied-adjustment"], r
    return r["complete"], [i["detail"].split("): ")[0] + ")" for i in r["issues"]]


class TestARowOnATickerARenameRetired(unittest.TestCase):
    @rule(R.US_CORP_13)
    def test_unapplied_until_the_line_is_in(self):
        unapplied = ("unapplied basis adjustment: ZZQ ADJUST of +3.00 on 2025-06-30 found no "
                     "open long lots (the position was closed)")
        for added, want, lots in (
                ("", [(3.0, "30 sh x 0.1/sh per [[distributions]]")],
                 [("ZZR", 20.0, 102.0), ("ZZR", 60.0, 300.0)]),
                (LINE, [(6.0, "60 sh x 0.1/sh per [[distributions]]")],
                 [("ZZR", 20.0, 102.0), ("ZZR", 60.0, 306.0)])):
            with self.subTest(added=added), tempfile.TemporaryDirectory() as d:
                console = _run(d, {"margin": "taxable", "cash": "taxable"},
                               {"margin/a.tt": MARGIN + added, "cash/c.tt": CASH}, DIST)
                self.assertEqual(_rows(d, "margin"), want)
                self.assertEqual("margin's count leaves out cash's rename ZZQ -> ZZR (x2)" in console,
                                 not added, console)
                diag = Path(d, "work", ".blend_gains_wash.json.diag")
                self.assertEqual(unapplied in (diag.read_text() if diag.exists() else ""),
                                 not added)
                self.assertEqual(_lots(d), lots)
                self.assertEqual(unapplied in console, not added, console)
                # Not ready while the row is unapplied in the pass that is
                # filed (backlog TJ-6125).
                self.assertEqual(_issues(d), (True, []) if added else (False, [
                    "ZZQ: margin's ADJUST of +3.00 on 2025-06-30 was NOT applied (an unapplied "
                    "basis adjustment) in the gains pass across accounts, the one filed, and in "
                    "no account's own pass (reports/margin_wash.sum)"]))

    @rule(R.US_CORP_13)
    def test_a_rename_the_pass_applies_after_the_record_date(self):
        # third buys 5 ZZQ on 2025-02-03, between cash's copy of the rename
        # (02-02) and its own (02-05): the pass applies it on 02-05 and
        # holds margin's ZZQ on the record date 02-03; margin's row is
        # applied (backlog TJ-6160: a guard that skipped it left 300.00).
        files = {"margin/a.tt": MARGIN,
                 "cash/c.tt": CASH,
                 "third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ 20 USD 10 -200 0\n"
                               "BUYSELL 2025-02-03 09:30:00 ZZQ 5 USD 10 -50 0\n"
                               "SPLIT 2025-02-05 00:00:00 ZZQ ZZR 2\n"}
        dist = DIST.replace("2025-06-30", "2025-02-03")
        with tempfile.TemporaryDirectory() as d:
            _run(d, {"margin": "taxable", "cash": "taxable", "third": "taxable"}, files, dist)
            self.assertEqual(_rows(d, "margin"), [(3.0, "30 sh x 0.1/sh per [[distributions]]")])
            self.assertEqual(_lots(d), [("ZZR", 20.0, 101.0), ("ZZR", 60.0, 303.0),
                                        ("ZZR", 50.0, 252.5)])
            # cash's own pass, where its rename of 02-02 closed ZZQ, leaves
            # its row unapplied: that pass's report is a figure short, the
            # filed figures hold the row: an advisory, the books ready
            # (backlog TJ-6125's review).
            r = _readiness(d)
            self.assertEqual((r["complete"], r["issues"]), (True, []))
            self.assertEqual([(a["kind"], a["detail"]) for a in r["advisories"]], [
                ("unapplied-adjustment",
                 "ZZQ: cash's ADJUST of +1.00 on 2025-02-03 was not applied in cash's own pass "
                 "(reports/cash.sum), which is not the one filed: the gains pass across "
                 "accounts, the one filed, applies it (reports/cash_wash.sum)")])


if __name__ == "__main__":
    unittest.main()
