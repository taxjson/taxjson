"""The planning views count a replacement a registered account sent to an account
the files do not show, or that is on its way between two of yours, as the run does
(CA-SL-16; backlog TJ-6492): they said a loss sale today was safe, and the run then
denied the loss for good.

Made-up ticker and accounts; 100 shares, a loss of 400.00."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.ca_loss_runs import denied, run_books
from _support.planning_radar_row import base_rows
from _support.planning_tools import _row
from tax_rules import rule
from tax_rules.dual import tx
from taxjson.bin import taxjson_wash_radar
from taxjson.rules import ids as R

Z = "ZYQ.TO"
TODAY = "2025-02-16"


def _radar(taxable, registered, day=TODAY):
    """The advice for the share, as `tjs wash-radar --json` gives it."""
    with tempfile.TemporaryDirectory() as tmp:
        args = ["--country", "canada", "--date", day, "--all", "--json"]
        for kind, rows in (("taxable", taxable), ("sheltered", registered)):
            path = Path(tmp) / f"{kind}_base.json"
            path.write_text(json.dumps({"transactions": base_rows(
                [dict(_row(d, Z, q, n, account=a, action=act), **dict(more))
                 for act, d, q, n, a, *more in rows], "canada")}))
            args += [f"--{kind}", str(path)]
        out = io.StringIO()
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()),
              mock.patch("sys.argv", ["wash-radar", *args])):
            taxjson_wash_radar.main()
    return next(r for s in json.loads(out.getvalue())["sections"] for r in s["rows"] if r["ticker"] == Z)


def _run(taxable, registered):
    def _txs(rows):
        return [tx(act, d, Z, q, n, currency="CAD", account=a, **dict(more))
                for act, d, q, n, a, *more in rows]
    return denied(run_books(_txs(taxable), _txs(registered))[0])


HELD = ("BUYSELL", "2024-01-10", 100, 1000, "margin")
BUY = ("BUYSELL", "2025-01-28", 100, 600, "r1")
SENT = ("TRANSFER", "2025-02-14", -100, 0, "r1")


class TestSharesSentOut(unittest.TestCase):
    @rule(R.CA_PLAN_01, R.CA_SL_16)
    def test_a_loss_sale_today(self):
        sale = ("BUYSELL", TODAY, -100, 600, "margin")
        for name, registered, category, want in (
                ("sent out", [BUY, SENT], "LOCKED", 400.0),
                ("part sent out, the rest sold", [BUY, ("TRANSFER", "2025-02-10", -40, 0, "r1"),
                                                  ("BUYSELL", "2025-02-12", -60, 420, "r1")],
                 "LOCKED", 160.0),
                ("sold before the older ones were sent", [
                    ("BUYSELL", "2024-06-03", 100, 600, "r2"), BUY,
                    ("BUYSELL", "2025-02-10", -100, 700, "r1"),
                    ("TRANSFER", "2025-02-14", -100, 0, "r2")], "CAUTION", 0.0),
                ("moved to another of yours", [BUY, SENT, ("TRANSFER", "2025-02-14", 100, 0, "r2")],
                 "LOCKED", 400.0),
                ("still held", [BUY], "LOCKED", 400.0)):
            with self.subTest(name):
                row = _radar([HELD], registered)
                self.assertEqual(row["category"], category)
                self.assertEqual(_run([HELD, sale], registered), want)
                if category == "LOCKED":
                    self.assertIn(f"for up to {want / 4:g} of your 100", row["advisory"])
                self.assertEqual("sent out with no arrival in your books" in row["advisory"],
                                 "sent out" in name)
                self.assertEqual("moved to another of your accounts" in row["advisory"], "moved" in name)

    @rule(R.CA_PLAN_01, R.CA_SL_16)
    def test_a_loss_already_sold(self):
        sold = ("BUYSELL", "2025-01-20", -100, 600, "margin")
        back = ("TRANSFER", "2025-02-14", 100, 0, "r2")
        older = ("BUYSELL", "2024-06-03", 100, 600, "r2")
        older_sent = [("BUYSELL", "2024-06-03", 40, 240, "r1"), ("BUYSELL", "2025-01-28", 60, 360, "r1")]
        outside = "100 of them sent out with no arrival in your books, taken as still held"
        for name, registered, words, sells, denied_now in (
                ("sent out", [BUY, SENT], f"'r1' 100, {outside}", [("r9", 100)], 400.0),
                ("sent out with older ones", [*older_sent, SENT], f"'r1' 100, {outside}",
                 [("r9", 100)], 240.0),
                ("moved", [BUY, SENT, back], "'r2' 100", [("r2", 100)], 400.0),
                ("moved beside older ones", [older, BUY, SENT, back], "'r2' 200", [("r2", 200)], 400.0),
                ("part moved, each account with its own", [
                    ("BUYSELL", "2024-12-22", 100, 600, "r1"), ("BUYSELL", "2025-01-12", 100, 600, "r2"),
                    ("TRANSFER", "2025-01-13", -20, 0, "r2"), ("TRANSFER", "2025-01-13", 20, 0, "r1")],
                 "'r1' 120, sheltered 'r2' 80", [("r1", 120), ("r2", 80)], 400.0)):
            with self.subTest(name):
                row = _radar([HELD, sold], registered)
                self.assertEqual(row["category"], "VIOLATION")
                total = sum(n for _a, n in sells)
                self.assertIn(f"Sell {total}.0000 shares (sheltered {words})", row["advisory"])
                self.assertEqual(sum(b["qty"] for b in row["rescue"]), total)
                self.assertEqual([b.get("sent_out") for b in row["rescue"] if "sent_out" in b],
                                 [100.0] if sells[0][0] == "r9" else [])
                self.assertEqual(_run([HELD, sold], registered), denied_now)
                # The sales it names, on its last day, rescue the whole loss.
                there = [("TRANSFER", "2025-02-15", 100, 0, "r9")] if sells[0][0] == "r9" else []
                self.assertEqual(_run([HELD, sold], [*registered, *there, *(
                    ("BUYSELL", "2025-02-18", -n, 6 * n, a) for a, n in sells)]), 0.0)

    @rule(R.CA_PLAN_01, R.CA_SL_16)
    def test_shares_the_files_may_show_elsewhere_are_not_taken_as_sent_out(self):
        sold = ("BUYSELL", "2025-01-20", -100, 600, "margin")
        # (the plan's shares, entered by hand in the taxable account that got them)
        typed = ("BUYSELL", "2025-02-14", 100, 600, "margin", ("source", "margin/own.tt"))
        # (r2's 75 went to r1, whose own two rows net first)
        netted = [("BUYSELL", "2024-06-21", 75, 450, "r1"), ("TRANSFER", "2025-01-23", -75, 0, "r1"),
                  ("TRANSFER", "2025-01-31", 75, 0, "r1"), ("BUYSELL", "2025-02-06", -75, 450, "r1"),
                  ("BUYSELL", "2024-05-24", 75, 450, "r2"), ("BUYSELL", "2025-01-07", 100, 600, "r2"),
                  ("BUYSELL", "2025-01-22", -100, 600, "r2"), ("TRANSFER", "2025-01-31", -75, 0, "r2")]
        # (the same, r2's 75 in two parts)
        parts = [r for r in netted if r[:2] != ("TRANSFER", "2025-01-31")] + [
            ("TRANSFER", "2025-01-30", -75, 0, "r2"), ("TRANSFER", "2025-01-31", 35, 0, "r1"),
            ("TRANSFER", "2025-02-03", 40, 0, "r1")]
        # (r2's 80 went to r1 as 10 and 70, which sold them; r1's older 40 went elsewhere)
        loose = [("BUYSELL", "2024-05-13", 40, 240, "r1"), ("TRANSFER", "2025-01-09", 10, 0, "r1"),
                 ("TRANSFER", "2025-01-10", -40, 0, "r1"), ("TRANSFER", "2025-01-14", 70, 0, "r1"),
                 ("BUYSELL", "2025-01-21", -80, 480, "r1"), ("BUYSELL", "2024-09-08", 40, 240, "r2"),
                 ("BUYSELL", "2024-12-28", 40, 240, "r2"), ("TRANSFER", "2025-01-09", -80, 0, "r2")]
        for name, taxable, registered, sells, want in (
                ("withdrawn in kind", [HELD, sold, typed], [BUY, SENT], ["taxable"], 400.0),
                ("netted in the other account", [HELD, sold], netted, [], 0.0),
                ("netted there, in two parts", [HELD, sold], parts, [], 0.0),
                ("in two parts, not netted", [HELD, sold], loose, [], 0.0)):
            with self.subTest(name):
                row = _radar(taxable, registered)
                self.assertEqual([b["holder"] for b in row["rescue"] or []], sells)
                self.assertNotIn("sent out", row["advisory"])
                self.assertEqual(row["category"] == "VIOLATION", want > 0.0)
                self.assertEqual(_run(taxable, registered), want)


if __name__ == "__main__":
    unittest.main()
