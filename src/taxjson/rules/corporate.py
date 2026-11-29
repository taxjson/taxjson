"""The declared corporate event, separate from its pool movement."""
from typing import Any


SHARE_EXCHANGE_ELECTIONS = frozenset({"rollover_s_85_1_5", "sheltered_default"})


def is_share_exchange(row: Any) -> bool:
    """A declared share exchange, never inferred from a ticker change."""
    return (getattr(row, "action", "") == "SPLIT"
            and bool((getattr(row, "symbol_new", "") or "").strip())
            and getattr(row, "symbol_new", "").strip() != getattr(row, "symbol", "")
            and (getattr(row, "corp_election", "") or "") in SHARE_EXCHANGE_ELECTIONS)
