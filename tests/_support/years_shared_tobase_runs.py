"""Shared test helpers: a per-year project whose years share one
tobase.map, each year run.

Shared from: test_stale_books_one_table
"""
from pathlib import Path

from _support.cli_command_runs import _tjs

# The years' settings (one taxable account, the exports shared, one
# tobase.map every year reads) and their made-up trades.
_TOML = ('[settings]\nyear = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
         'source_currencies = []\ntax_date = "settle"\nprovince = "ON"\n'
         'inputs_dir = "../inputs"\ntobase_map = "../tobase.map"\n\n'
         '[accounts.margin]\ntype = "taxable"\n')


def shared_tobase_years(top: Path, trades: str, years=(2023, 2024)) -> Path:
    """`top`: inputs/margin/trades.tt holding `trades`, an empty tobase.map
    beside the year folders, and each of `years` with its taxjson.toml and
    an empty ticker.map, run in turn (`tjs run --no-input`)."""
    (top / "inputs" / "margin").mkdir(parents=True)
    (top / "inputs" / "margin" / "trades.tt").write_text(trades, encoding="utf-8")
    (top / "tobase.map").write_text("", encoding="utf-8")
    for year in years:
        (top / str(year)).mkdir()
        (top / str(year) / "taxjson.toml").write_text(_TOML.format(year=year), encoding="utf-8")
        (top / str(year) / "ticker.map").write_text("", encoding="utf-8")
        r = _tjs(top / str(year), "run", "--no-input")
        assert r.returncode == 0, r.stderr[-3000:]
    return top
