"""The refusal of one broker's id with two contents deletes a row, never
a file (backlog TJ-6289).

TJ-5034's refusal of one id in two exports with different content
offered "keep only the export with the right copy of the row (a.csv or
b.csv; remove the other from the account's folder, or the row from
it)". Taken as the first way out, removing a whole export drops every
other row that file alone holds: a deposit the other export lacks leaves
the books with nothing said. The way out now names the two rows and
keeps both files, as the messages of TJ-5225 and TJ-5226 do; so does
the message of an amount the parse derives, which offered "(or keep one
export of those rows)"; `tjs run --strict`'s stop says the same. All
data synthetic.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from taxjson.lib import cash_events as CE
from taxjson.lib import cash_lines as CL
from taxjson.lib import timezones as TZ

from tax_rules import rule
from taxjson.rules import ids as R
from _support.qt_spinoff import _cli

CB_H = ("ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
        "Price at Transaction,Subtotal,Total (inclusive of Fees and/or Spread),"
        "Fees and/or Spread,Notes\n")


def _deposit(amount, row_id="CB-SYN-0001", day="2026-03-02"):
    return (f"{row_id},{day} 16:24:11 UTC,Deposit,USD,{amount},USD,1.00,{amount},"
            f"{amount},0.00,Deposit from bank\n")


# a.csv holds the id at 100 and a deposit of its own (row 3) that b.csv
# lacks; b.csv the id at 120.
A_ROWS = _deposit("100.00") + _deposit("40.00", "CB-SYN-0002", "2026-03-05")
B_ROWS = _deposit("120.00")


class TestTheRefusalKeepsBothFiles(unittest.TestCase):
    def _events(self):
        from _support.parser_cash import parsed_cash_events
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        out = []
        with patch.object(TZ, "local_tz_name", return_value="America/Toronto"):
            for name, rows in (("a.csv", A_ROWS), ("b.csv", B_ROWS)):
                p = Path(td.name) / name
                p.write_text(CB_H + rows, encoding="utf-8")
                out += [dict(e, label="coins", broker="coinbase", file=name,
                             book="coins/coinbase")
                        for e in parsed_cash_events("coinbase", p)]
        return out

    @rule(R.CA_FX_07)
    def test_the_way_out_names_the_rows_and_keeps_both_files(self):
        evs = self._events()
        self.assertEqual(sorted(e["amount"] for e in evs), [40.0, 100.0, 120.0])
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files(evs)
        msg = str(cm.exception)
        self.assertIn("the copies differ in the amount: 100.00 in a.csv:2", msg)
        self.assertIn("delete the wrong copy's row from its export (a.csv:2 or b.csv:2), "
                      "keeping both files (a file taken out would take its other rows "
                      "with it), then `tjs run`", msg)
        # Taking a.csv out would drop its deposit of 40.00 (row 3) with nothing said.
        self.assertNotIn("remove the other", msg)
        self.assertNotIn("keep only the export", msg)

    def test_an_amount_the_parse_derives_keeps_both_files_too(self):
        def move(f, amount):
            e = CL.move("2026-03-02", "USD", amount, where=f,
                        desc="Kraken hybridearndeposit USD, over what was parked")
            e.update(file=f, book="coins/kraken", label="coins", line_where=f"{f}:2",
                     _broker_id="X-1", _derived=True)
            return e
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([move("kraken_a.csv", 500.0), move("kraken_b.csv", 600.0)])
        msg = str(cm.exception)
        self.assertIn("the same in both exports, keeping both files, then `tjs run`", msg)
        self.assertNotIn("keep one export", msg)

    def test_the_run_and_its_strict_stop_say_the_same(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        root.chmod(0o700)
        (root / "inputs" / "coins").mkdir(parents=True)
        (root / "taxjson.toml").write_text(
            '[settings]\nyear = 2026\ncountry = "canada"\n'
            'local_timezone = "America/Toronto"\n[accounts.coins]\ntype = "taxable"\n'
            'crypto = true\n')
        for name, rows in (("a.csv", A_ROWS), ("b.csv", B_ROWS)):
            (root / "inputs" / "coins" / name).write_text(CB_H + rows, encoding="utf-8")
        r = _cli(root, "run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        both = r.stdout + r.stderr
        self.assertIn("delete the wrong copy's row from its export (a.csv:2 or b.csv:2)",
                      both)
        self.assertNotIn("remove the other", both)
        r = _cli(root, "run", "--strict")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("delete the wrong copy's row from its export, keeping both files",
                      r.stderr)
        self.assertNotIn("keep only the export", r.stderr)


if __name__ == "__main__":
    unittest.main()
