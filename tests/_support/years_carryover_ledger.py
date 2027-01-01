"""Shared test helpers: the carryover ledger.

Shared from: test_fix_tj1422_ledger
"""
import json
import os
import subprocess

from taxjson.lib.dispatch import python_module_argv
import _paths


REPO_ROOT = _paths.REPO
_PYPATH = os.pathsep.join(str(REPO_ROOT / p) for p in (
    "src", "packages/taxjson-fetch/src"))
_TOML = ('[settings]\nyear = 2023\ncountry = "canada"\n'
         'base_currency = "CAD"\nsource_currencies = []\n'
         'tax_date = "settle"\nprovince = "ON"\n'
         'inputs_dir = "../inputs"\n\n'
         '[accounts.margin]\ntype = "taxable"\n\n'
         '[estimate]\nother_income = 50000\n')
_CLAIM = '\n[carryover]\nclaimed = { 2022 = 40.00 }\n'


def _close_2022(folder, gain=100.0, applied=0.0, year=2022):
    """2022's (`year`'s) close-year lock in the project folder's filed/: the return
    applied `applied` of older losses to `gain`, so what `_CLAIM` has beyond it is a
    later year's T1A and the ledger has nothing to ask (TJ-6557)."""
    (folder / "filed").mkdir(exist_ok=True)
    (folder / "filed" / f"{year}.json").write_text(json.dumps({
        "year": year, "country": "canada", "totals": {"realized": gain, "dispositions": 1},
        "carryforwards": {"net_capital_loss": {
            "opening": applied, "opening_source": "none", "created": 0.0,
            "applied": applied, "closing": 0.0}}}))


def _cli(root, *args, broken=None, width="0"):
    env = dict(os.environ, TAXJSON_WIDTH=width, NO_COLOR="1",
               TAXJSON_OFFLINE="1")
    env["PYTHONPATH"] = os.pathsep.join(
        ([str(broken)] if broken else [])
        + [_PYPATH, env.get("PYTHONPATH", "")])
    return subprocess.run(
        python_module_argv("taxjson.bin.taxjson_run",
                           ["-C", str(root), *map(str, args)]),
        cwd=REPO_ROOT, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, env=env, timeout=900)


def _ledger_on_books(root):
    """The ledger with the year's own lock not read, the books' figure for its
    row: what close-year and the estimate ask for (cli/carry_ledger
    `_ledger_doc`'s `on_books`, which was `tjs carryover`'s hidden --on-books:
    TJ-5639), as its JSON document."""
    from pathlib import Path
    from taxjson.cli.carry_ledger import _ledger_doc
    return _ledger_doc(Path(root), on_books=True)


_GAIN_2022 = ("BUYSELL 2022-02-01 09:30:00 ZZQA.TO 50 CAD 10.00 -500.00 0.00\n"
              "BUYSELL 2022-08-01 09:30:00 ZZQA.TO -50 CAD 12.00 600.00 0.00\n")
