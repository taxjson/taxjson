"""Shared test helpers: a Canadian margin project whose exports spell a
symbol in more than one letter case, and the ticker.map lines that say
which they are (lib/symbol_case; backlog TJ-4622, TJ-5073).
"""
from pathlib import Path

from _support.qt_gambit_transfers import _config


def case_project(td, name, files, ticker_map='', year=2024, beside=None):
    """`td`/`name`: one taxable account, margin, of `files` ({name: text}
    in inputs/margin/), `ticker_map` its ticker.map (none when empty), and
    `beside` ({a path under the project: text}: a holdings file)."""
    root = Path(td) / name
    (root / 'inputs' / 'margin').mkdir(parents=True)
    (root / 'taxjson.toml').write_text(_config(year=year))
    if ticker_map:
        (root / 'ticker.map').write_text(ticker_map)
    for fname, text in files.items():
        (root / 'inputs' / 'margin' / fname).write_text(text)
    for rel, text in (beside or {}).items():
        (root / rel).write_text(text)
    return root
