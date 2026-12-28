"""What a Questrade split row
states, as the parse records it beside the books (tax-logic CA-XLIST-02
/ US-XLIST-02; backlog TJ-5947): its evidence text, written to the
parse's sidecar work/<account>_questrade_split_evidence.state (never to
a row of the books), and how the names the exports use for a line
compare with the row's company name. A leaf the parser
(lib/brokerages/questrade), the parse tool (bin/taxjson_brokerage) and
the merge's second reading (lib/questrade_split_readings, lib/listing_placement)
read. An income row carries none (TJ-6302)."""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional

# A name's verdict against the row's (`evidence_text` lines).
EQUAL, DIFFERENT, NEITHER = "eq", "diff", "neither"
# A Symbol cell's kind: a listing (dotted: SYQ.TO), a bare ticker, an
# internal or dotted dividend code, or blank.
CELL_LISTING, CELL_BARE, CELL_CODE, CELL_BLANK = "listing", "bare", "code", "blank"
# The evidence of a row whose reading failed in the parse (its own fault,
# never the books'): the merge's second reading then says it did not run.
FAILED = "failed"
# The key a split row carries its evidence under between the parser and
# taxjson-brokerage, which takes it off before the books (no row field).
EVIDENCE_KEY = "listing_evidence"
# The sidecar's kind and its name beside the parse's output.
SIDECAR_KIND = "split_evidence"
SIDECAR_SUFFIX = "_split_evidence.state"


def evidence_text(*, n: Optional[float], q: Optional[float], cell: str, row: str,
                  name: str, side: str, own: str, at: str,
                  lines: Dict[str, str], names: Optional[Dict[str, str]] = None) -> str:
    """A row's evidence: what it states, as the parse read it.
    `n`: its "ON N SHS" (None where it prints none); `q`: its signed
    Quantity (the units received); `cell`: its
    Symbol cell's kind (CELL_*); `row`: its key (base `row_key`); `name`: its
    company name (the parse's description key); `side`: its currency;
    `own`: the listing its cell takes in that currency; `at`: the listing
    the parse booked it on; `lines`: {listing: EQUAL | DIFFERENT | NEITHER}
    for each line of its root the account's exports use, its name there
    against the row's; `names`: {listing: the name the exports use it
    under}, for the words of the second reading."""
    return json.dumps({"n": n, "q": q, "cell": cell, "row": row, "name": name,
                       "side": side, "own": own, "at": at, "lines": lines,
                       "names": names or {}},
                      sort_keys=True, separators=(",", ":"))


def read_evidence(text: str) -> Optional[Dict[str, Any]]:
    """`evidence_text`'s facts, None for an empty or unreadable text."""
    if not text:
        return None
    try:
        facts = json.loads(text)
    except ValueError:
        return None
    return facts if isinstance(facts, dict) else None


def name_verdict(name: str, other: str) -> str:
    """How `other` (a company name as the parse keys it) compares with
    `name`: EQUAL word for word, DIFFERENT where the two clearly name two
    companies (lib/cross_listings `companies_differ`), else NEITHER (a
    renamed fund keeps its line: only the count can bring it in)."""
    if name == other:
        return EQUAL
    from taxjson.lib.cross_listings import companies_differ
    from taxjson.lib.symbol_codes import exact_name
    return DIFFERENT if companies_differ(exact_name(name), exact_name(other)) else NEITHER


def merge_verdicts(verdicts: Iterable[str]) -> str:
    """One line's verdict over the names the exports use it under: EQUAL
    when one is the row's, DIFFERENT only when every one names another
    company, else NEITHER."""
    v = set(verdicts)
    return EQUAL if EQUAL in v else DIFFERENT if v == {DIFFERENT} else NEITHER


def sidecar_text(rows: Iterable[Dict[str, Any]]) -> str:
    """The sidecar's text: {"kind": SIDECAR_KIND, "rows": [{"source",
    "source_key", "id", "evidence"}, ...]} in the parse's row order."""
    return json.dumps({"kind": SIDECAR_KIND, "rows": list(rows)},
                      indent=1, sort_keys=True) + "\n"
