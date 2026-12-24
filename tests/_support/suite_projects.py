"""Shared test helpers: synthetic projects that test modules had each built
with a private, identical copy of one function (backlog TJ-5630).
scripts/check_architecture.py counts the private builders left
(`project_builders`: a function, method, nested function or lambda outside
tests/_support/, at any depth, that makes a folder under inputs/, copies a
project folder of the repository, runs `tjs init`, or writes a
taxjson.toml it does not also read), and the count only falls: a module
that needs one of these imports it from here, under its old name. The
builders of one shape live beside it: tt_projects (.tt books),
qt_projects (Questrade exports), kraken_projects, years_projects (year
folders), cli_init_projects and cli_command_runs (`tjs init`),
suite_work_projects (books written into work/), ca_estimate_projects.

Shared from: test_cli_audit_2026_09, test_fix_1029_r7c_forms,
test_fix_backlog_runcon, test_fix_1029_r2_usyear,
test_prior_fx_cash_close_in_the_input_fingerprint,
test_first_run_summary_and_detectors, test_sanity_difference_hints,
test_stats_all_history_pooled_cost, test_inkind_values_at_the_contract_size,
test_cash_mergers_and_cash_in_lieu, test_printed_totals_and_unreadable_books
"""
import json
import os
from pathlib import Path

from tax_rules.dual import settings_for

# test_cli_audit_2026_09: a margin and a crypto account, and margin's gains
# file of 2024 with one sale.
MARGIN_CRYPTO_TOML = (
    '[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\ncountry = "canada"\n'
    'base_currency = "CAD"\nsource_currencies = []\n'
    '[accounts.margin]\ntype = "taxable"\n'
    '[accounts.crypto]\ntype = "taxable"\ncrypto = true\n')

MARGIN_GAINS = {"summary": {"year": "2024", "total_gain": 100.0},
                "transactions": [{"action": "BUYSELL", "symbol": "AAA.TO",
                                  "date": "2024-03-01",
                                  "date_settle": "2024-03-04",
                                  "quantity": -10, "qty": 10, "gain": 100.0,
                                  "proceeds": 1100.0, "cost": 1000.0,
                                  "id": "abc", "account": "margin"}]}


def margin_crypto_project(td, year=2024, gains_year="2024"):
    """A Canadian project of `year` at `td` (MARGIN_CRYPTO_TOML), its
    inputs/margin and inputs/crypto folders empty, and work/margin_gains.json
    (MARGIN_GAINS) saying it was built for `gains_year`."""
    root = Path(td)
    (root / "taxjson.toml").write_text(MARGIN_CRYPTO_TOML.format(year=year))
    (root / "work").mkdir()
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "crypto").mkdir(parents=True)
    g = json.loads(json.dumps(MARGIN_GAINS))
    g["summary"]["year"] = gains_year
    (root / "work" / "margin_gains.json").write_text(json.dumps(g))
    return root


def taxable_tt_project(root, country="canada", year=2025, tt=None, settings="",
                       accounts=("margin",), ticker_map=""):
    """A project at `root` (test_fix_1029_r7c_forms): each of `accounts`
    taxable with its inputs folder, `ticker_map` as ticker.map, `settings`
    added to [settings], and `tt` (when given) as the first account's
    trades.tt."""
    root = Path(root)
    cur = "CAD" if country == "canada" else "USD"
    root.mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(
        f'[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\n'
        f'country = "{country}"\nbase_currency = "{cur}"\n'
        f'source_currencies = []\n{settings}\n'
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in accounts))
    (root / "ticker.map").write_text(ticker_map)
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True, exist_ok=True)
    if tt is not None:
        (root / "inputs" / accounts[0] / "trades.tt").write_text(tt)
    return root


def canada_2024_project(root: Path, accounts: str, **settings) -> Path:
    """A Canadian project of 2024 at `root` (test_fix_backlog_runcon): the
    [settings] table (`settings` added) and the `accounts` text, the folder
    private to its owner."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "taxjson.toml").write_text(
        settings_for("canada", **dict({"year": 2024,
                                       "source_currencies": []},
                                      **settings))
        + accounts, encoding="utf-8")
    os.chmod(root, 0o700)
    return root


def us_toml(year, tail="", inputs_dir=None):
    """A US project's taxjson.toml (test_fix_1029_r2_usyear): one taxable
    account `margin`, `tail` after it."""
    return ('[settings]\ncountry = "usa"\n'
            f'year = {year}\nbase_currency = "USD"\n'
            + (f'inputs_dir = "{inputs_dir}"\n' if inputs_dir else "")
            + '\n[accounts.margin]\ntype = "taxable"\n' + tail)


def us_tt_project(root, year, book, tail=""):
    """A one-folder US project of the account `margin` (a .tt book)."""
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "margin" / "trades.tt").write_text(book)
    (root / "taxjson.toml").write_text(us_toml(year, tail))
    return root

# The two-year FX-cash project of
# tests/features/checks/test_prior_fx_cash_close_in_the_input_fingerprint.py:
# one taxable account holding US dollars, the FX-cash settings in `extra`.
FX_CASH_TOML = ('[settings]\nlocal_timezone = "America/Toronto"\nyear = {year}\ncountry = "canada"\n'
         'base_currency = "CAD"\nsource_currencies = ["USD"]\noption_grant_timing_since = 2025\n'
         '{extra}[accounts.margin]\ntype = "taxable"\n')


def write_fx_cash_toml(root: Path, year: int, extra: str) -> Path:
    """`root`/taxjson.toml from FX_CASH_TOML for `year`, `extra` added to [settings]."""
    path = Path(root) / "taxjson.toml"
    path.write_text(FX_CASH_TOML.format(year=year, extra=extra), encoding="utf-8")
    return path


def fx_cash_project(root: Path, year: int, extra: str, rows: str) -> Path:
    """A project at `root`: FX_CASH_TOML for `year` with `extra`, and `rows` as
    inputs/margin/rows.tt."""
    root = Path(root)
    (root / "inputs" / "margin").mkdir(parents=True)
    write_fx_cash_toml(root, year, extra)
    (root / "inputs" / "margin" / "rows.tt").write_text(rows, encoding="utf-8")
    return root


def settings_files_project(tmp, *, country="canada", year=2025, accounts=None,
                           files=None, extra_settings=""):
    """A project at `tmp`: taxjson.toml (tax_rules.dual's settings_for of
    `country` and `year`, `extra_settings`, then `accounts`, a taxable
    `margin` when none) and `files` ({path: text}) below it."""
    root = Path(tmp)
    (root / "taxjson.toml").write_text(
        settings_for(country, year=year, source_currencies=[])
        + extra_settings
        + (accounts or '[accounts.margin]\ntype = "taxable"\n'))
    for rel, text in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def accounts_files_project(root, *, country="canada", year=2025, accounts=None,
                           files=None, settings=""):
    """A project at `root`: taxjson.toml, an empty ticker.map and one
    inputs/<account>/ per account; `files` maps "account/name" to its
    text."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    accounts = accounts or {"margin": "taxable"}
    cur = "CAD" if country == "canada" else "USD"
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = {year}\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n{settings}\n'
        + "".join(f'[accounts.{a}]\ntype = "{t}"\n'
                  for a, t in accounts.items()))
    (root / "ticker.map").write_text("")
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True, exist_ok=True)
    for name, text in (files or {}).items():
        acct, _, fn = name.partition("/")
        (root / "inputs" / acct / fn).write_text(text)
    return root


def prior_record_project(root, year, accounts=("margin",), prior=None):
    """A Canadian project at `root` (made) of `year`, `prior` its
    prior_year_record when given: `accounts` all taxable, each with an
    empty inputs folder, an empty ticker.map."""
    root.mkdir(parents=True, exist_ok=True)
    head = ('[settings]\nlocal_timezone = "America/Toronto"\n'
            f'year = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
            'source_currencies = []\n')
    if prior:
        head += f'prior_year_record = "{prior}"\n'
    (root / "taxjson.toml").write_text(head + "".join(
        f'[accounts.{a}]\ntype = "taxable"\n' for a in accounts))
    (root / "ticker.map").write_text("")
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True, exist_ok=True)
    return root


def transfers_kept_project(root, accounts, year=2025, extra=""):
    """A Canadian project of `accounts` ({name: type}, a sheltered one
    a TFSA) with transfers kept, and its input folders."""
    head = ('[settings]\nlocal_timezone = "America/Toronto"\n'
            f'year = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
            'source_currencies = []\n')
    body = "".join(
        f'[accounts.{a}]\ntype = "{t}"\n'
        + ('plan = "tfsa"\ntransfers = true\n' if t == "sheltered" else "")
        for a, t in accounts.items())
    (root / "taxjson.toml").write_text(head + body + extra)
    (root / "ticker.map").write_text("")
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True, exist_ok=True)
    return root


def country_files_project(td, country, files, *, accounts=("margin",), year=2025,
                          **settings):
    """A project at `td`/`country` (made): taxjson.toml (settings_for of
    `country` and `year`, `settings` added, then `accounts`: names, all
    taxable, or {name: type}) and `files` ({path: text}) below it."""
    root = Path(td) / country
    root.mkdir(parents=True, exist_ok=True)
    if not isinstance(accounts, dict):
        accounts = {a: "taxable" for a in accounts}
    acc = "".join(f'[accounts.{a}]\ntype = "{t}"\n'
                  for a, t in accounts.items())
    (root / "taxjson.toml").write_text(
        settings_for(country, year=year, **settings) + acc)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def append_capital_gains_dividends(root, *entries):
    """[[capital_gains_dividends]] entries (symbol, account) for 2025,
    amount "all", appended to taxjson.toml."""
    with (root / "taxjson.toml").open("a") as f:
        for sym, acct in entries:
            f.write(f'\n[[capital_gains_dividends]]\nsymbol = "{sym}"\n'
                    f'year = 2025\namount = "all"\n'
                    + (f'account = "{acct}"\n' if acct else ""))
