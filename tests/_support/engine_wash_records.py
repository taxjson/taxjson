"""Shared test helpers: the wash passes' records of the files they wrote.

Shared from: test_model_result_cli, test_assigned_call_sale_shows_the_premium_gross
"""
from pathlib import Path


def rerecord_wash_files(work: Path) -> None:
    """Record each wash-adjusted gains file of `work` again as the wash
    pass that wrote it would have, with what it read (every member's base
    and plain gains as they are now), its blend and roster kept. For a test
    that edits a wash file, or a gains file a wash pass read, on purpose to
    set up another state of the books (a damaged money key, an older
    taxjson's rows): a wash file its record does not describe is a replaced
    one, refused before the state the test sets up is reached (backlog
    TJ-6000)."""
    from taxjson.lib.records import read_record
    from taxjson.lib.report_model import WASH_FIELD, record_wash_inputs
    for w in sorted(Path(work).glob("*_gains_wash.json")):
        rec = (read_record(w) or {}).get(WASH_FIELD)
        if not (isinstance(rec, dict) and isinstance(rec.get("inputs"), dict)):
            continue
        record_wash_inputs(w.parent, [w], [w.with_name(n) for n in rec["inputs"]],
                           blend=str(rec.get("blend")), configured=rec.get("books"))
