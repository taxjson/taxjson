"""Shared test helpers: a command run in this process for its document
(pipeline/dispatch `run_captured`, `Captured`: the ledger's `_ledger_run`,
the estimate's `_estimate_run`), faked from the text it would have printed.

Shared from: test_carry_back_ledger, test_lock_carry_forward_and_back,
test_carry_back_claim_pending_past_a_lock, test_carry_back_left_out_marks_only_a_move,
test_filed_year_locks_and_the_years_around_them,
test_negative_futures_buy_rbc_spinoff_parent_and_carry_back_lock,
test_no_owner_defaults_zone_leaps_and_province
"""
import json

from taxjson.pipeline.dispatch import Captured


def printed(code: int = 0, stdout: str = "", stderr: str = "") -> Captured:
    """What `run_captured` gives back for a command that exited `code` and
    printed `stdout` and `stderr`: one JSON document handed over as the
    object it parses to (lib/json_out `DocumentSink`), any other text kept
    as text (TJ-5921)."""
    try:
        doc = json.loads(stdout)
    except ValueError:
        return Captured(code, stderr, (), stdout)
    return Captured(code, stderr, (doc,), "")


def handed(doc, code: int = 0, stderr: str = "") -> Captured:
    """A command that handed over the document `doc` and exited `code`."""
    return Captured(code, stderr, (doc,), "")
