"""The broker-lots reader's date grammar on the supported Pythons (TJ-2829).

`parse_broker_lots` (model/evidence.py) reads a lot's date with
`date.fromisoformat`, whose grammar Python 3.11 widened: "20240102" was no
date on 3.10 and is 2024-01-02 from 3.11 on, so the purchase drafter fell
back to the total basis on one Python and drafted the lot on the other.
The floor is past that change since Python 3.12 became it (pyproject.toml
`requires-python`): every supported Python gives the one answer pinned
here, and a floor moved back under 3.11 fails. Synthetic data only.
"""
import re
import sys
import tomllib
import unittest
from decimal import Decimal

import _paths
from taxjson.lib.purchase_drafts import broker_lot_floats
from taxjson.model import evidence as V


def _floor():
    """(major, minor) of pyproject.toml's `requires-python`."""
    with open(_paths.REPO / "pyproject.toml", "rb") as f:
        spec = tomllib.load(f)["project"]["requires-python"]
    m = re.fullmatch(r">=(\d+)\.(\d+)", spec)
    assert m, spec
    return int(m.group(1)), int(m.group(2))


class TestOneDateGrammarOnEverySupportedPython(unittest.TestCase):

    LOT = (V.BrokerLot("2024-01-02", Decimal("5"), Decimal("10.00")),)

    def test_a_basic_format_date_is_the_dashed_dates_lot(self):
        # Python 3.10 read no lot here (None: the drafter's total-basis
        # fallback); every Python from 3.11 on reads the dashed date's lot.
        self.assertEqual(V.parse_broker_lots("20240102 5 10.00"), self.LOT)
        self.assertEqual(V.parse_broker_lots("2024-01-02 5 10.00"), self.LOT)
        # Written back in the writer's own dashed form.
        self.assertEqual(
            V.format_broker_lots(V.parse_broker_lots("20240102 5 10.00")),
            "2024-01-02 5 10.00")

    def test_the_drafter_reads_the_lot_not_its_fallback(self):
        self.assertEqual(broker_lot_floats("20240102 5 10.00"),
                         [("2024-01-02", 5.0, 10.0)])

    def test_no_supported_python_predates_the_wider_grammar(self):
        self.assertGreaterEqual(_floor(), (3, 11))
        self.assertGreaterEqual(sys.version_info[:2], _floor())


if __name__ == "__main__":
    unittest.main()
