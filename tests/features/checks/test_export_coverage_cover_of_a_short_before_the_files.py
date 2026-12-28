"""The export-end warning does not count a short's cover as a purchase
(TJ-1358, TJ-5234).

A Questrade export that stops before the year end holds a purchase the
broker marks "COVER SHORT."; the short it covers was sold before the files,
and a `.tt` OPENING line of a negative quantity says so. The export-end walk
(lib/export_coverage `open_positions`) read the cover as a purchase, so the
run named a position the account does not hold: "Questrade exports for
margin end 2025-05-05 with open positions (SYN.TO 10)", while `tjs list`
showed none. The walk reads a broker-marked close as the engine does
(lib/unbacked_close `CloseWalk`): a cover with no short behind it in the
broker's own rows adds no long.

Each book also buys 5 ZZQ.TO and keeps them, so the warning is said and what
it names is read: ZZQ.TO alone.

Synthetic data: made-up tickers, the helper's made-up account number.
"""
import unittest
from pathlib import Path

from _support.cli_command_runs import _tjs
from _support.qt_projects import qt_margin_project
from _tmpfiles import private_dir

_TOML = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
         'source_currencies = []\noption_grant_timing_since = 2025\n\n'
         '[accounts.margin]\ntype = "taxable"\n')


def _row(day, action, symbol, words, qty, price):
    """One Questrade activity line of a trade settled the day it was made
    ({a}: the helper's account number)."""
    net = -qty * price if action == "Buy" else qty * price
    units = qty if action == "Buy" else -qty
    return (f"{day} 09:30:00 AM,{day} 12:00:00 AM,{action},{symbol},{words},{units},"
            f"{price:.2f},{net:.2f},0.00,{net:.2f},CAD,{{a}},Trades,Individual")


_KEPT = _row("2025-04-03", "Buy", "ZZQ.TO", "ZZQ CORP", 5, 20.0)
_COVER = _row("2025-03-03", "Buy", "SYN.TO", "SYN CORP COVER SHORT.", 10, 40.0)
_SALE = _row("2025-05-05", "Sell", "SYN.TO", "SYN CORP", 10, 70.0)
_SAID = "Questrade exports for margin end 2025-05-05 with open positions (ZZQ.TO 5);"


class TestACoverIsNoPositionAtTheExportsEnd(unittest.TestCase):

    def _run(self, rows, opening):
        root = qt_margin_project(Path(private_dir()) / "p", toml=_TOML, rows=rows)
        (root / "inputs" / "margin" / "short.tt").write_text(opening + "\n", encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])
        return root, r.stdout + r.stderr

    def test_a_cover_then_a_purchase_and_its_sale(self):
        # TJ-1358: the cover, a purchase of 10 a month later and its sale. The
        # opening is the line `tjs find-missing-history
        # --write-missing-history` writes for the cover.
        root, said = self._run(
            [_COVER, _row("2025-04-03", "Buy", "SYN.TO", "SYN CORP", 10, 50.0), _KEPT, _SALE],
            "OPENING 2025-03-02 SYN.TO -10 cost=unknown")
        self.assertIn(_SAID, said)
        self.assertNotIn("SYN.TO 10", said)
        held = _tjs(root, "list")
        self.assertEqual(held.returncode, 0, held.stderr[-2000:])
        self.assertNotIn("SYN.TO", held.stdout)
        self.assertIn("ZZQ.TO", held.stdout)

    def test_a_purchase_before_the_marked_cover(self):
        # TJ-5234: the short is a .tt line of the year before; an unmarked
        # purchase comes first, then the marked cover, then a sale of 10.
        _root, said = self._run(
            [_row("2025-02-03", "Buy", "SYN.TO", "SYN CORP", 10, 50.0), _COVER, _KEPT, _SALE],
            "OPENING 2024-12-31 SYN.TO -10 cost=unknown")
        self.assertIn(_SAID, said)
        self.assertNotIn("SYN.TO 10", said)


if __name__ == "__main__":
    unittest.main()
