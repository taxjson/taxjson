"""Shared test helpers: the sub-command documents the checklist's steps read
(lib/checklist `_step_doc`), with the keys each step needs at values that
say nothing.

A step reads a document without a key it needs as attention, never as
nothing to say (the re-read of 2026-12-05, its first finding), and the
commands always print these keys. A test's stub of one starts here and
gives only the keys its case is about: each value below reads as the key's
absence did before, so the stub means what it meant.
"""


def form_export_doc(**keys) -> dict:
    """`tjs form-export --json` (Schedule 3 unless `form` is given)."""
    return {"form": "schedule3", "manual_reporting_required": [],
            "readiness": {"complete": True, "issues": []}, **keys}


def option_boundary_doc(**keys) -> dict:
    """`tjs option-boundary --json` (its rows: option_boundary_row)."""
    return {"rows": [], "missing_books": [], "since_warning": False, **keys}


def option_boundary_row(**keys) -> dict:
    """A row of `tjs option-boundary --json`: no amendment, no finding, no
    question (lib/option_boundary writes the three keys on every row)."""
    return {"action": "", "attention": False, "question": False, **keys}


def pending_doc(**keys) -> dict:
    """`tjs elections --pending --json` (no account's event pending, no
    saved election of another country's rules)."""
    return {"accounts": {}, "wrong_country": [], **keys}


def t1135_doc(**keys) -> dict:
    """`tjs t1135 --json` (`filing_required` null: not decided)."""
    return {"classification_status": "verdict_holds", "filing_required": None,
            "country_review_symbols": [], "total_settled": True,
            "cash_not_counted": [], "properties": [], "year_complete": True, **keys}


def fx_cash_v1_doc(**keys) -> dict:
    """`tjs fx-cash --json` of the default ledger (v1)."""
    return {"ledger": "v1", "active": True, "overdrafts_in_year": {}, **keys}


def carryover_doc(**keys) -> dict:
    """`tjs carryover --json` (no year in its ledger)."""
    return {"rows": [], **keys}


def reconcile_slips_doc(**keys) -> dict:
    """`tjs reconcile-slips ... --json` (nothing to reconcile)."""
    return {"counts": {}, "rows": [], **keys}


def sanity_doc(**keys) -> dict:
    """`tjs sanity --json` (nothing compared, nothing differs, no account
    left unchecked)."""
    return {"groups": [], "uncovered_accounts": [], "discrepancies": [],
            "incomplete": {"notes": 0, "accounts": 0, "unread": 0}, **keys}
