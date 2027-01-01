"""Shared test helpers: RBC Direct exports whose dividends give only the
net (NON-RES TAX WITHHELD: the gross and the tax inferred at an assumed
15%; backlog TJ-5548), beside paid dividends and TAX rows; the projects
that read them (and one whose payment a listing fix moves: TJ-6176),
`tjs` run at a given width, a stage tool, and a book row's mark
rewritten in place.

Shared from: test_rbc_assumed_withholding_is_said,
test_rbc_assumed_withholding_in_reports, test_rbc_assumed_withholding_exact,
test_rbc_withholding_rate_line, test_tt_withholding_mark,
test_rbc_assumed_withholding_in_planning, test_rbc_assumed_withholding_in_summaries
"""
import json
import os
import re
import subprocess
from pathlib import Path

import _hermetic
import _paths
from _support.filing_run_record import left_by_the_run
from _support.rbc_rows import HDR, row
from taxjson.lib.dispatch import python_module_argv

NAME = "ZZQX HOLDINGS PLC"
# Synthetic broker account numbers, one per account label.
BROKER_IDS = ("99900099", "99990099", "99999099", "99000099", "90000099")
_ENV = _hermetic.environ(TAXJSON_OFFLINE="1", PYTHONPATH=str(_paths.REPO / "src"),
                         NO_COLOR="1", **_hermetic.home_vars(_hermetic.HOME))


def div(date, net, *, sym="ZZQX", cur="USD", shares="100", acct=BROKER_IDS[0],
        activity="Dividends", words=""):
    """A dividend row that gives only its net (`words` before NON-RES: a
    record date, PAYMENT IN LIEU OF DIVIDEND)."""
    return row(date, activity, sym, NAME, "0", "", net, cur,
               f"{NAME} {words + ' ' if words else ''}NON-RES TAX WITHHELD ON {shares} SHS",
               acct=acct)


def plain(date, amount, *, sym="ZZQX", cur="USD", acct=BROKER_IDS[0]):
    """A dividend row that gives its gross (no tax on it)."""
    return row(date, "Dividends", sym, NAME, "0", "", amount, cur,
               f"{NAME} CASH DIV ON 100 SHS", acct=acct)


def taxrow(date, amount, *, sym="ZZQX", cur="USD", acct=BROKER_IDS[0]):
    """A TAX row the export gives as the payer withheld it."""
    return row(date, "Taxes", sym, NAME, "0", "", amount, cur,
               f"{NAME} NON-RESIDENT TAX PAID", acct=acct)


def buy(date="January 10, 2024", *, sym="ZZQX", cur="USD", acct=BROKER_IDS[0]):
    return row(date, "Buy", sym, NAME, "100", "20.00", "-2009.95", cur,
               f"{NAME} UNSOLICITED DA", acct=acct)


def export(*rows, as_of="Feb 3, 2025"):
    """An RBC activity export holding `rows`."""
    return f'"Activity Export as of {as_of} at 8:47:00 am ET"\n\n' + HDR + "".join(rows)


def t5(account="margin", gross="100.00", tax="20.00", cur="USD",
       broker=None):
    """One T5 table of slips.toml: box 15 the gross, box 16 the tax."""
    return (f'[[slip]]\ntype = "T5"\nissuer = "RBC"\naccount = "{account}"\n'
            f'currency = "{cur}"\n'
            + (f'broker_account = "{broker}"\n' if broker else "")
            + f'boxes = {{ 15 = {gross}, 16 = {tax} }}\n')


def slips(*tables, year=2024):
    return f"year = {year}\n\n" + "\n".join(tables)


def build(tmp, name, files, *, country="canada", year=2024, settings="",
          accounts=("margin",), account_lines=""):
    """A project `name` under `tmp`: `files` ({path under inputs/: text}),
    taxjson.toml for `country` and `year` with `settings` added under
    [settings], each of `accounts` taxable (`account_lines` added under
    each)."""
    root = Path(tmp) / name
    for rel, text in files.items():
        p = root / "inputs" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if country == "usa":
        head = ('[settings]\nlocal_timezone = "America/New_York"\n'
                f'year = {year}\ncountry = "usa"\nbase_currency = "USD"\n'
                'source_currencies = ["CAD"]\n')
    else:
        head = ('[settings]\nlocal_timezone = "America/Toronto"\n'
                f'year = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
                'source_currencies = ["USD"]\n'
                f'option_grant_timing_since = {year}\n')
    body = "".join(f'\n[accounts.{a}]\ntype = "taxable"\n{account_lines}'
                   for a in accounts)
    (root / "taxjson.toml").write_text(head + settings + body, encoding="utf-8")
    return root


def listing_fixed(tmp, name, map_text):
    """A project `name` under `tmp` (2026) with a listing-fixed payment:
    account qt's RBC rows of QZAX on USD rows (a transfer-in of 24, a
    dividend giving only its net, 8.00, a sale of 24 for 288), read as
    QZAX.TO because ibm's IB statement transfers the listing out under
    another name (_support/symbols_listing_suffix); `other` bought 24
    QZAX.TO for 240; ticker.map `map_text` (TJ-6176)."""
    from _support.symbols_listing_suffix import RBC_H, _config, _rbc, ib_statement
    root = Path(tmp) / name
    for a in ("ibm", "qt", "other"):
        (root / "inputs" / a).mkdir(parents=True)
    (root / "taxjson.toml").write_text(_config("canada")
                                       + '\n[accounts.other]\ntype = "taxable"\n')
    statement = ib_statement()
    acct = re.search(r"U[0-9]{7}", statement).group(0)
    (root / "inputs" / "ibm" / f"{acct}_2026.csv").write_text(statement)
    (root / "inputs" / "other" / "other.tt").write_text(
        "BUYSELL 2026-01-12 09:30:00 QZAX.TO 24 CAD 10 240.00 0\n")
    co = "QZALPHA MINES CORP"
    (root / "inputs" / "qt" / "rbc.csv").write_text(
        RBC_H + _rbc("2026-09-03", "Transfers", "QZAX", co, "24", "0", "USD", "TRANSFER IN")
        + _rbc("2026-09-29", "Dividends", "QZAX", co, "0", "8.00", "USD",
               f"{co} NON-RES TAX WITHHELD ON 24 SHS")
        + _rbc("2026-10-05", "Sell", "QZAX", co, "-24", "288", "USD", f"SOLD 24 {co}",
               price="12"))
    (root / "ticker.map").write_text(map_text, encoding="utf-8")
    return root


def tjs(root, *args, width=120, check=True):
    """`tjs -C ROOT ARGS` in a child process at `width` columns (0: the
    captured form): (rc, stdout, stderr)."""
    env = dict(_ENV, TAXJSON_WIDTH=str(width))
    r = subprocess.run(python_module_argv("taxjson.bin.taxjson_run")
                       + ["-C", str(root), *args], capture_output=True,
                       text=True, env=env, stdin=subprocess.DEVNULL,
                       check=False, timeout=600)
    if check and r.returncode != 0:
        raise AssertionError(f"{args}: rc {r.returncode}\n{r.stdout[-3000:]}\n"
                             f"{r.stderr[-3000:]}")
    return r.returncode, r.stdout, r.stderr


def tool(module, *args, cwd):
    """A stage tool (`taxjson.bin.<module>`) in a child process run in
    `cwd`: (rc, stdout, stderr)."""
    r = subprocess.run(python_module_argv(f"taxjson.bin.{module}") + list(args),
                       capture_output=True, text=True, cwd=cwd,
                       env=dict(_ENV, TAXJSON_WIDTH="0"), stdin=subprocess.DEVNULL,
                       check=False, timeout=600)
    return r.returncode, r.stdout, r.stderr


def set_mark(path, actions, value):
    """Rewrite in place the `withholding_basis` of `path`'s marked rows
    whose action is one of `actions` to `value` (JSON text: '"guessed"',
    '""', 'null'), the file's modification time kept and its record's
    hash, where it has one, that of the new bytes (`left_by_the_run`), so the books' run-state check still reads it
    as the run's and the reader meets the value. Returns the count."""
    path = Path(path)
    st = path.stat()
    text = path.read_text(encoding="utf-8")
    marked = [t.get("action") for t in json.loads(text)["transactions"]
              if t.get("withholding_basis") == "assumed"]
    hits = list(re.finditer(r'"withholding_basis":\s*"assumed"', text))
    assert len(hits) == len(marked), (path, len(hits), len(marked))
    n = 0
    for m, action in reversed(list(zip(hits, marked))):
        if action in actions:
            text = text[:m.start()] + f'"withholding_basis": {value}' + text[m.end():]
            n += 1
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    left_by_the_run(path)
    return n
