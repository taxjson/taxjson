"""Shared test helpers: the run's T5 box 18 split of hand-written books.

Every view reads the split `tjs run` writes (work/box18.json: lib/cg_dividends
`run_split`), never one of its own (backlog TJ-5674). A test that writes a
project's books by hand writes that file too, as the run's box18 row does
(pipeline/run `_box18_build`): the entries of its taxjson.toml over each
configured account's native book, each row's part from its base book.
"""
import json
from pathlib import Path

from taxjson.lib import cg_dividends as CGD
from taxjson.lib.income_dating import IncomeRules
from taxjson.project.accounts import accounts_of
from taxjson.project.settings import settings_of
from taxjson.project.toml_io import read_toml


def _native_books(work: Path, cfg: dict) -> dict:
    """{account: its native book of the kind taxjson.toml gives it
    (lib/cg_dividends native_book)} of the configured accounts whose book
    is in `work`, as the run's box18 row reads its members'."""
    out = {n: CGD.native_book(work, n, bool(a.crypto)) for n, a in accounts_of(cfg).items()}
    return {n: p for n, p in out.items() if p.is_file()}


def write_split(root, base_books: bool = True) -> Path:
    """work/box18.json of the project `root` (its taxjson.toml, its books
    in work/), as a full run writes it; returns its path. `base_books`
    False: a fixture with native books only, in the base currency (its
    native rows are its base ones)."""
    root = Path(root)
    work = root / "work"
    cfg = read_toml(root / "taxjson.toml")
    natives = {a: json.loads(p.read_text(encoding="utf-8")).get("transactions") or []
               for a, p in _native_books(work, cfg).items()}
    rules = IncomeRules.from_settings(settings_of(cfg))
    split = CGD.box18_split(cfg, natives, base_books=work if base_books else None,
                            date_of=rules.income_date)
    out = work / CGD.SPLIT_FILE
    out.write_text(json.dumps(CGD.split_doc(split or CGD.Box18Split()), indent=2,
                              sort_keys=True) + "\n", encoding="utf-8")
    return out
