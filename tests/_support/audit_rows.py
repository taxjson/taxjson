"""Shared test helpers: taxjson-audit in process and its rows.

Shared from: test_fix_1029_r4_audit
"""
import json

from _support.cli_inproc import tool_inproc
from taxjson.bin import taxjson_audit as AUDIT
from taxjson.model.transaction import TaxTransaction


def _audit(argv):
    """taxjson-audit in process: (rc, the --json document, stderr)."""
    rc, text, err = tool_inproc(AUDIT.main, [*argv, "--json"])
    return rc, (json.loads(text) if text.strip() else {}), err


def _row(**kw) -> dict:
    """One parsed row with the id the parsers give it (its content)."""
    kw.setdefault("account", "margin")
    kw.setdefault("date_settle", kw["date"])
    return TaxTransaction(**kw).to_dict()
