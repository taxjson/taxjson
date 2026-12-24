"""The declared corporate event, separate from its pool movement."""
from typing import Any, Optional


SHARE_EXCHANGE_ELECTIONS = frozenset({"rollover_s_85_1_5", "sheltered_default"})


def is_share_exchange(row: Any, election: Optional[str] = None) -> bool:
    """A declared share exchange, never inferred from a ticker change.
    `election`: an account's own election of the row's event, read in
    place of the row's (backlog TJ-6030)."""
    if election is None:
        election = getattr(row, "corp_election", "") or ""
    return (getattr(row, "action", "") == "SPLIT"
            and bool((getattr(row, "symbol_new", "") or "").strip())
            and getattr(row, "symbol_new", "").strip() != getattr(row, "symbol", "")
            and election in SHARE_EXCHANGE_ELECTIONS)
