"""Allocate stated cash costs of a digital-asset conversion (US-CRYPTO-01).

Reg. 1.1001-7(b)(2)(ii)(A), (b)(5)(ii), and (c): from 2025, the fee
reduces the disposed asset's proceeds. Reg. 1.1012-1(h) leaves the
received asset's basis at FMV. The parser's evidence identifies the
fee, so unrelated purchases or coin-denominated fees are not guessed.
"""
from typing import Any, Callable, Dict, List, Optional

from taxjson.parsers.toolbox.assets import CONVERSION_FEE_KEY
from taxjson.rules import ids as R
from taxjson.rules.country import USA, canonical_country


def characterize_conversion_fees(
        rows: List[Dict[str, Any]], *, country: Optional[str],
        note_rule: Optional[Callable[[Dict[str, Any], str], None]] = None) -> None:
    """Consume conversion evidence, applying the date-specific US rule once."""
    us = bool(country) and canonical_country(country) == USA
    for row in rows:
        fee = row.pop(CONVERSION_FEE_KEY, None)
        if fee is None or not us or str(row.get("date", "")) < "2025-01-01":
            continue
        # Both amounts lose the acquisition-side charge: the sale nets
        # it, and the acquisition returns to the pre-fee stated FMV.
        row["net_amount"] -= fee
        row["fee"] = fee if row["quantity"] < 0 else 0.0
        if note_rule is not None:
            note_rule(row, R.US_CRYPTO_01)
