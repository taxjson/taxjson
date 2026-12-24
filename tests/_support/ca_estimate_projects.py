"""Shared test helpers: the one-book Canadian project the estimate's tests
(minimum tax, its carry-over, the foreign tax credit) run, the builder
those modules had each kept a private, identical copy of (backlog
TJ-5630), with the child-process CLI it runs (`_cli`, `_ok`, which those
modules import too).

Shared from: test_additional_tax_carryover, test_foreign_tax_credit_limit,
test_incremental_minimum_tax
"""
import os
import subprocess
from pathlib import Path

from taxjson.lib.dispatch import python_module_argv
import _paths

SRC = _paths.REPO / "src"


def _cli(root: Path, *args: str) -> subprocess.CompletedProcess:
    """`tjs -C root args...` from this tree's sources (width 0)."""
    env = dict(os.environ, PYTHONPATH=str(SRC), TAXJSON_OFFLINE="1",
               TAXJSON_WIDTH="0")
    return subprocess.run(
        python_module_argv("taxjson.bin.taxjson_run")
        + ["-C", str(root), *args],
        capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
        timeout=600)


def _ok(r: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    """`r`, a finished `tjs` run, which must have succeeded."""
    if r.returncode != 0:
        raise AssertionError(f"rc {r.returncode}\n{r.stdout[-2000:]}\n"
                             f"{r.stderr[-2000:]}")
    return r


def estimate_run_project(tmp: str, book: str, tail: str = "") -> Path:
    """A Canadian project of 2025 at `tmp`/p (Ontario): one taxable `margin`
    whose book is `book` (inputs/margin/book.tt), `tail` after the
    account's table; `tjs run` done."""
    root = Path(tmp) / "p"
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "taxjson.toml").write_text(
        '[settings]\nlocal_timezone = "America/Toronto"\n'
        'year = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
        'source_currencies = []\nprovince = "ON"\n'
        '[accounts.margin]\ntype = "taxable"\n' + tail)
    (root / "inputs" / "margin" / "book.tt").write_text(book)
    _ok(_cli(root, "run", "--no-input"))
    return root
