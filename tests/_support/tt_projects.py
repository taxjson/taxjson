"""Shared test helpers: synthetic projects whose books are .tt files (the
hand-entry format), each a builder that test modules had kept a private,
identical copy of (backlog TJ-5630; scripts/check_architecture.py
`project_builders` counts the private builders left, and the count only
falls). A module imports the builder it needs under its old name.

Shared from: test_unknown_account_and_accounts_without_books,
test_filed_locks_in_the_input_fingerprint, test_soft_readers_check_the_year,
test_wash_explain_and_ranked_views, test_slip_line_suggested_file,
test_option_yield_mult_of_one_hundred, test_manual_flag_names_a_real_rebuy,
test_holdings_snapshots_empty_ids_and_count, test_digit_leading_positionals,
test_handoff_snapshot_phantom_shares,
test_inventory_keeps_a_negative_grant_premium, test_opening_snapshots,
test_stats_call_shorts_mini_assignments_and_noon_splits
"""
import json
import os
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from _qa_project import gains, project, tj, toml
from taxjson.lib.dispatch import python_module_argv
import _paths

REPO_ROOT = _paths.REPO
SRC = REPO_ROOT / "src"


def _cli(root: Path, *args: str) -> subprocess.CompletedProcess:
    """`tjs -C ROOT ARGS` in a child process of this tree's code (width 0,
    offline)."""
    env = dict(os.environ, PYTHONPATH=str(SRC), TAXJSON_OFFLINE="1",
               TAXJSON_WIDTH="0")
    return subprocess.run(
        python_module_argv("taxjson.bin.taxjson_run",
                           ["-C", str(root), *args]),
        capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
        timeout=300)


def _run(root: Path) -> None:
    """`tjs run` in ROOT, which must succeed."""
    r = _cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def _typed_accounts_toml(year, accounts, extra=""):
    """A Canadian taxjson.toml of `year`: `extra` in [settings], then each
    (name, type) of `accounts`."""
    t = (f'[settings]\nyear = {year}\ncountry = "canada"\n'
         f'base_currency = "CAD"\nsource_currencies = []\n{extra}')
    for n, ty in accounts:
        t += f'[accounts.{n}]\ntype = "{ty}"\n'
    return t


def typed_tt_project(tmp, accounts, tts, year=2024, extra=""):
    """A Canadian project at `tmp`: its taxjson.toml (_typed_accounts_toml)
    and each of `tts` ({account: .tt text}) as
    inputs/<account>/<account>.tt."""
    root = Path(tmp)
    (root / "taxjson.toml").write_text(_typed_accounts_toml(year, accounts, extra))
    for acct, text in tts.items():
        d = root / "inputs" / acct
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{acct}.tt").write_text(text)
    return root


def _taxable_accounts_toml(year, accounts, country="canada"):
    """A taxjson.toml of `country` and `year` whose `accounts` are all
    taxable."""
    cur = "CAD" if country == "canada" else "USD"
    return (f'[settings]\ncountry = "{country}"\nyear = {year}\n'
            f'base_currency = "{cur}"\nsource_currencies = []\n'
            + "".join(f'\n[accounts.{a}]\ntype = "taxable"\n'
                      for a in accounts))


def taxable_trades_project(root, year, accounts, books, country="canada"):
    """A project at `root` (made): _taxable_accounts_toml, an empty
    ticker.map, and each of `books` ({account: .tt text}) as
    inputs/<account>/trades.tt."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(_taxable_accounts_toml(year, accounts, country))
    (root / "ticker.map").write_text("")
    for a, text in books.items():
        d = root / "inputs" / a
        d.mkdir(parents=True, exist_ok=True)
        (d / "trades.tt").write_text(text)
    return root


def settle_tt_project(root, accounts, year=2025):
    """A Canadian project at `root` (settlement dates, Ontario, option grant
    timing from 2025): accounts {name: (type, .tt text)}, each book as
    inputs/<name>/trades.tt."""
    t = (f'[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\ncountry = "canada"\n'
         f'province = "ON"\nbase_currency = "CAD"\nsource_currencies = []\n'
         f'tax_date = "settle"\noption_grant_timing_since = 2025\n')
    for name, (typ, tt) in accounts.items():
        t += f'[accounts.{name}]\ntype = "{typ}"\n'
        (root / "inputs" / name).mkdir(parents=True)
        (root / "inputs" / name / "trades.tt").write_text(tt)
    (root / "taxjson.toml").write_text(t)


def typed_books_project(tmp: str, country: str, year: int, books: dict,
                        types: dict) -> Path:
    """A project at `tmp`/p of `country` and `year`: the accounts of `types`
    ({account: type}), each of `books` ({account: lines}) as
    inputs/<account>/<account>.tt."""
    root = Path(tmp) / "p"
    base = "USD" if country == "usa" else "CAD"
    toml = (f'[settings]\nlocal_timezone = "America/Toronto"\n'
            f'year = {year}\ncountry = "{country}"\n'
            f'base_currency = "{base}"\nsource_currencies = []\n')
    for acct, typ in types.items():
        toml += f'[accounts.{acct}]\ntype = "{typ}"\n'
    (root / "inputs").mkdir(parents=True)
    (root / "taxjson.toml").write_text(toml)
    for acct, lines in books.items():
        d = root / "inputs" / acct
        d.mkdir()
        (d / f"{acct}.tt").write_text("\n".join(lines) + "\n")
    return root


def margin_rows_project(root, rows, settings="", country="canada", year=2025,
                        name="trades.tt"):
    """A one-account project (taxable `margin`) whose books are `rows` (a .tt
    file, or another export named `name`); `settings` added to [settings]."""
    root = Path(root)
    (root / "inputs" / "margin").mkdir(parents=True)
    base = "CAD" if country == "canada" else "USD"
    (root / "taxjson.toml").write_text(
        f'[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\n'
        f'country = "{country}"\nbase_currency = "{base}"\n'
        f'source_currencies = []\n{settings}\n'
        f'[accounts.margin]\ntype = "taxable"\n')
    (root / "ticker.map").write_text("")
    (root / "inputs" / "margin" / name).write_text(rows)
    return root


def trades_run_project(td: str, country: str, trades: dict, tmap: str = "",
                       files: dict = None, year: int = 2025, extra: str = "",
                       run: bool = True) -> Path:
    """A project at `td`/p of `country` and `year` whose accounts (all
    taxable) hold the .tt lines of `trades` ({account: text, empty for an
    empty folder}), `files` ({path: text}) beside them, `tmap` as
    ticker.map, `extra` in [settings]; `tjs run` done unless `run` is
    false."""
    root = Path(td) / "p"
    cur = "CAD" if country == "canada" else "USD"
    for a in trades:
        (root / "inputs" / a).mkdir(parents=True)
        if trades[a]:
            (root / "inputs" / a / "trades.tt").write_text(trades[a])
    for rel, text in (files or {}).items():
        (root / rel).write_text(text)
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n' + extra
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in trades))
    (root / "ticker.map").write_text(tmap)
    if run:
        _run(root)
    return root


def books_run_project(td, books, *, country="canada", year=2025):
    """A project at `td`/p of `country` and `year`: each of `books`
    ({account: .tt text}, all taxable) as inputs/<account>/trades.tt, an
    empty ticker.map; `tjs run` done."""
    root = Path(td) / "p"
    for acct, text in books.items():
        (root / "inputs" / acct).mkdir(parents=True)
        (root / "inputs" / acct / "trades.tt").write_text(text)
    (root / "ticker.map").write_text("")
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "{country}"\n'
        f'base_currency = "{"USD" if country == "usa" else "CAD"}"\n'
        'source_currencies = []\n'
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in books))
    tj(root, "run", "--no-input")
    return root


def _taxable_2024_toml(accounts=("margin",)):
    """A Canadian taxjson.toml of 2024 whose `accounts` are all taxable."""
    return ('[settings]\ncountry = "canada"\nyear = 2024\n'
            'base_currency = "CAD"\nsource_currencies = []\n'
            + "".join(f'[accounts.{a}]\ntype = "taxable"\n'
                      for a in accounts))


def taxable_2024_project(root: Path, accounts=("margin",), trades=None) -> Path:
    """A Canadian project of 2024 at `root` (made): _taxable_2024_toml, an
    empty ticker.map, and `trades` (when given) as the first account's
    inputs/<account>/trades.tt."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(_taxable_2024_toml(accounts))
    (root / "ticker.map").write_text("")
    if trades is not None:
        d = root / "inputs" / accounts[0]
        d.mkdir(parents=True, exist_ok=True)
        (d / "trades.tt").write_text(trades)
    return root


def typed_books_run_project(td: str, files, *, country="canada", year=2025,
                            accounts=None, settings="") -> Path:
    """A project at `td`/p of `country` and `year`: the accounts of
    `accounts` ({account: type}, a taxable `margin` when none), each of
    `files` ({account: .tt text, or (file name, text)}) in its inputs
    folder, `settings` added, an empty ticker.map; `tjs run` done."""
    root = Path(td) / "p"
    accounts = accounts or {"margin": "taxable"}
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True)
    for a, text in files.items():
        name, text = text if isinstance(text, tuple) else ("trades.tt", text)
        (root / "inputs" / a / name).write_text(text)
    cur = "CAD" if country == "canada" else "USD"
    (root / "taxjson.toml").write_text(
        f'[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\n'
        f'country = "{country}"\nbase_currency = "{cur}"\n'
        f'source_currencies = []\n{settings}\n'
        + "".join(f'[accounts."{a}"]\ntype = "{t}"\n'
                  for a, t in accounts.items()))
    (root / "ticker.map").write_text("")
    r = _cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    return root


_PHANTOM = '[{"symbol": "ZZZ.TO", "account": "margin"}]'


def phantom_tt_project(root, year, tt, *, settings="", phantoms=_PHANTOM):
    """A Canadian project at `root` of `year` (option grant timing from 2025,
    `settings` added): `tt` as inputs/margin/m.tt, and the phantom entries
    `phantoms` (JSON; none when None) as the .tt OPENING cost=unknown
    lines they convert to."""
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "canada"\n'
        f'base_currency = "CAD"\nsource_currencies = []\n'
        f'option_grant_timing_since = 2025\n{settings}'
        f'[accounts.margin]\ntype = "taxable"\n')
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "margin" / "m.tt").write_text(tt)
    if phantoms is not None:
        # (the .tt OPENING cost=unknown lines the entries convert to)
        from taxjson.lib.tt_format import parse_tt_line
        from _mh import tt_lines, write_lines
        rows = [r for r in (parse_tt_line(ln, "margin")
                            for ln in tt.splitlines()) if r]
        write_lines(root / "inputs", tt_lines(
            rows, json.loads(phantoms), until=f"{year}-12-31"))


def _grant_year():
    """A year whose January 2 is past: the grant-timed writes' year."""
    t = date.today()
    return t.year if t >= date(t.year, 1, 3) else t.year - 1


def _grant_symbol():
    """The put the grant-timed books write: expiring 15 January next year."""
    return f"SYN{(date.today().year + 1) % 100:02d}0115P00001000.TO"


def grant_timed_project(root, accounts, rows):
    """A Canadian project under option grant timing, each account
    writing `rows` (a .tt text), run; its option priced in the cache at
    0.10 a unit (10 a contract)."""
    year = _grant_year()
    sym = _grant_symbol()
    text = ('[settings]\nlocal_timezone = "America/Toronto"\n'
            f'year = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
            f'source_currencies = []\noption_grant_timing_since = {year}\n')
    for a in accounts:
        text += f'[accounts.{a}]\ntype = "taxable"\n'
        (root / "inputs" / a).mkdir(parents=True)
        (root / "inputs" / a / "m.tt").write_text(rows)
    (root / "taxjson.toml").write_text(text)
    tj(root, "run", "--no-input")
    (root / "work" / ".price_cache.json").write_text(json.dumps(
        {sym: {"price": 0.1, "currency": "CAD", "quote_symbol": sym,
               "asof": date.today().isoformat()}}))
    return sym


def _sales(root, sym):
    """The gains rows of `sym` with a quantity in the project at `root`."""
    return [g for g in gains(root) if g.get("qty") and g.get("symbol") == sym]


def snapshot_premium_sales(country, book):
    """The sales of SYNQ.US once `book` (inputs/margin/book.tt) is run in a
    project of `country` and 2026."""
    with tempfile.TemporaryDirectory() as d:
        root = project(d, "p", {"margin/book.tt": book})
        (root / "taxjson.toml").write_text(toml(country, year=2026))
        tj(root, "run", "--no-input")
        return _sales(root, "SYNQ.US")


def trades_run_project_2025(td: str, country: str, trades: dict, tmap: str = "",
                            files: dict = None) -> Path:
    """A project at `td`/p of `country` and 2025 whose accounts (all
    taxable) hold the .tt lines of `trades` ({account: text, empty for an
    empty folder}), `files` ({path: text}) beside them, `tmap` as
    ticker.map; `tjs run` done."""
    root = Path(td) / "p"
    cur = "CAD" if country == "canada" else "USD"
    for a in trades:
        (root / "inputs" / a).mkdir(parents=True)
        if trades[a]:
            (root / "inputs" / a / "trades.tt").write_text(trades[a])
    for rel, text in (files or {}).items():
        (root / rel).write_text(text)
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = 2025\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n'
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in trades))
    (root / "ticker.map").write_text(tmap)
    r = _cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    return root
