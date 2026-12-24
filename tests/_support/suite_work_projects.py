"""Shared test helpers: projects whose books are written by hand into work/
(a base book, a gains file), each a builder that test modules had kept a
private, identical copy of (backlog TJ-5630; scripts/check_architecture.py
`project_builders` counts the private builders left, and the count only
falls). A module imports the builder it needs under its old name.

Shared from: test_carryover_locks_and_standalone_inputs,
test_income_views_dating_roc_rows_and_kraken_fee,
test_damaged_lock_readers_and_handoff_report,
test_estimate_canadian_issuer_and_interest_wording
"""
import json
from pathlib import Path

from _support.filing_run_record import record_full_run


def base_book_project(root, year, rows, extra="", country="canada", cur="CAD"):
    """A one-account project at `root` (made) of `country` and `year`,
    `extra` in [settings]: an empty inputs/margin and `rows` as
    work/margin_base.json."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "inputs" / "margin").mkdir(parents=True, exist_ok=True)
    (root / "work").mkdir(exist_ok=True)
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n{extra}'
        f'[accounts.margin]\ntype = "taxable"\n')
    (root / "work" / "margin_base.json").write_text(
        json.dumps({"transactions": rows}))
    return root


def config_books_project(tmp, config, native=None, base=None, inputs=("margin",)):
    """A project folder: taxjson.toml, an input file per account in
    `inputs` (so the account 'has inputs'), and work/<acct>_raw.json /
    work/<acct>_base.json from `native` / `base` ({acct: [rows]})."""
    root = Path(tmp)
    root.mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(config)
    for a in inputs:
        d = root / "inputs" / a
        d.mkdir(parents=True, exist_ok=True)
        (d / "rows.tt").write_text("# synthetic\n")
    w = root / "work"
    w.mkdir(exist_ok=True)
    for a, rows in (native or {}).items():
        (w / f"{a}_raw.json").write_text(json.dumps({"transactions": rows}))
    for a, rows in (base or {}).items():
        (w / f"{a}_base.json").write_text(json.dumps({"transactions": rows}))
    return root


def _base(td: str, rows) -> Path:
    """`rows` as work/margin_base.json under `td`: the work folder."""
    work = Path(td) / "work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "margin_base.json").write_text(json.dumps(
        {"transactions": rows}))
    return work


def base_book_project_ca(root: Path, year: int, rows, extra: str = "") -> Path:
    """A Canadian one-account project at `root` (made) of `year`, `extra` in
    [settings]: an empty inputs/margin and `rows` as work/margin_base.json
    (_base)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "inputs" / "margin").mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "canada"\n'
        f'base_currency = "CAD"\nsource_currencies = []\n{extra}'
        f'[accounts.margin]\ntype = "taxable"\n')
    _base(str(root), rows)
    return root


def estimate_books_project(tmp, rows, base_rows=None, *, country="canada"):
    """A project with a hand-written gains file (and base book) for one
    taxable account; `tjs estimate --json` reads them."""
    root = Path(tmp)
    (root / "work").mkdir()
    cur = "CAD" if country == "canada" else "USD"
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = 2025\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n'
        + ('province = "ON"\n' if country == "canada" else "")
        + '[accounts.margin]\ntype = "taxable"\n')
    (root / "work" / "margin_gains.json").write_text(json.dumps(
        {"summary": {"year": 2025}, "transactions": rows,
         "inventory": [], "wash_sales": []}))
    if base_rows is not None:
        (root / "work" / "margin_base.json").write_text(json.dumps(
            {"transactions": base_rows}))
    record_full_run(root)       # (the estimate reads books a full run recorded)
    return root
