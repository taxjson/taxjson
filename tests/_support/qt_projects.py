"""Shared test helpers: synthetic projects whose books are Questrade
activity exports, each a builder that test modules had kept a private,
identical copy of (backlog TJ-5630; scripts/check_architecture.py
`project_builders` counts the private builders left, and the count only
falls). A module imports the builder it needs under its old name; where
the copies read a constant of their own module (the taxjson.toml, the
rows), it is a parameter here.

Shared from: test_t1135_map_migrated_to_ticker_map,
test_transfers_view_lines_and_types, test_sheltered_fees_counted_once,
test_moved_in_units_take_the_blended_cost, test_notown_undoes_an_own_move
"""
from pathlib import Path

from tax_rules.dual import settings_for

ACCT = "55500001"  # pii-ok


_QT = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,"
       "Price,Gross Amount,Commission,Net Amount,Currency,Account #,"
       "Activity Type,Account Type\n")


def qt_margin_project(root: Path, *, toml: str, rows) -> Path:
    """A one-account project at `root`: `toml` as taxjson.toml, and
    inputs/margin/questrade.csv holding `rows` (Questrade activity lines,
    {a} the made-up account number)."""
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "margin" / "questrade.csv").write_text(
        _QT + "\n".join(r.format(a=ACCT) for r in rows) + "\n")
    (root / "taxjson.toml").write_text(toml)
    return root


_QT_HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,"
            "Quantity,Price,Gross Amount,Commission,Net Amount,Currency,"
            "Activity Type,Account #,Account Type")


_TOML = """\
[settings]
country = "canada"
local_timezone = "America/Toronto"
tax_date = "settle"
year = {year}
base_currency = "CAD"
source_currencies = []
{extra}
[accounts.margin]
type = "taxable"
"""


def qt_activity_project(tmp, name, rows, *, year=2024, extra="", files=None):
    """A Canadian project at `tmp`/`name` (settlement dates) of `year`,
    `extra` in [settings]: `rows` (Questrade activity lines) as
    inputs/margin/activity.csv under its header, and `files` ({name:
    text}) beside it."""
    root = Path(tmp) / name
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "taxjson.toml").write_text(_TOML.format(year=year, extra=extra))
    if rows:
        (root / "inputs" / "margin" / "activity.csv").write_text(
            "\n".join([_QT_HEAD] + rows) + "\n")
    for fname, text in (files or {}).items():
        (root / "inputs" / "margin" / fname).write_text(text)
    return root


_QT_HEADER = ("Transaction Date,Settlement Date,Action,Symbol,"
              "Description,Quantity,Price,Gross Amount,Commission,"
              "Net Amount,Currency,Account #,Activity Type,Account Type\n")


def qt_margin_rrsp_project(root, margin_rows, rrsp_rows):
    """A Canadian project of 2025 at `root`: a taxable `margin` and a
    sheltered `rrsp`, each a questrade.csv of its rows under the header."""
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "rrsp").mkdir(parents=True)
    (root / "taxjson.toml").write_text(
        '[settings]\nyear = 2025\ncountry = "canada"\n'
        'base_currency = "CAD"\nsource_currencies = []\n'
        '[accounts.margin]\ntype = "taxable"\n'
        '[accounts.rrsp]\ntype = "sheltered"\n')
    (root / "inputs" / "margin" / "questrade.csv").write_text(
        _QT_HEADER + "".join(margin_rows))
    (root / "inputs" / "rrsp" / "questrade.csv").write_text(
        _QT_HEADER + "".join(rrsp_rows))


_QH = ("Transaction Date,Settlement Date,Action,Symbol,Description,"
       "Quantity,Price,Gross Amount,Commission,Net Amount,Currency,"
       "Activity Type,Account #,Account Type\n")


def _qt(acct_no: str, cur: str, *rows) -> str:
    """A Questrade activity export: rows of (date, action, description,
    quantity, price, net amount, activity type)."""
    out = _QH
    for d, act, desc, q, px, net, kind in rows:
        out += (f"{d},{d},{act},ZZQ,{desc},{q},{px:.2f},{net:.2f},0.00,"
                f"{net:.2f},{cur},{kind},{acct_no},Margin\n")
    return out


def qt_moved_project(root: Path, country: str, *qb_rows) -> Path:
    """qa buys 100 ZZQ at 2.00 and moves them out on 2024-03-01; qb
    receives them the next day (a move of your own), then `qb_rows`."""
    from tax_rules.dual import settings_for
    cur = "CAD" if country == "canada" else "USD"
    accounts = {
        "qa": _qt("99900001", cur,
                  ("2024-01-10", "Buy", "ZZQ CORP", 100, 2.0, -200.0,
                   "Trades"),
                  ("2024-03-01", "TF6", "ZZQ CORP TRANSFER OUT", -100,
                   0.0, 0.0, "Transfers")),
        "qb": _qt("99900002", cur,
                  ("2024-03-02", "TF6", "ZZQ CORP TRANSFER IN", 100, 0.0,
                   0.0, "Transfers"), *qb_rows)}
    root.mkdir(parents=True)
    (root / "taxjson.toml").write_text(
        settings_for(country, year=2024, source_currencies=[])
        + "".join(f'[accounts.{n}]\ntype = "taxable"\n' for n in accounts))
    for n, text in accounts.items():
        (root / "inputs" / n).mkdir(parents=True)
        (root / "inputs" / n / "questrade_2024.csv").write_text(text)
    return root


def qt_notown_project(root: Path, country: str, in_date: str,
                      notown: str = "") -> Path:
    """Account qa buys 100 ZZQ at 2.00 and transfers them out on
    2024-03-01; account qb receives 100 (TRANSFER BOOK VALUE 250.00) on
    `in_date` and sells them at 3.00 on 2024-06-03. `notown`: qb's
    notown.tt."""
    cur = "CAD" if country == "canada" else "USD"
    root.mkdir(parents=True)
    (root / "taxjson.toml").write_text(
        settings_for(country, year=2024, source_currencies=[])
        + '[accounts.qa]\ntype = "taxable"\n'
        + '[accounts.qb]\ntype = "taxable"\n')
    for acct in ("qa", "qb"):
        (root / "inputs" / acct).mkdir(parents=True)
    (root / "inputs" / "qa" / "questrade_2024.csv").write_text(
        _QH + f"2024-01-10,2024-01-11,Buy,ZZQ,ZZQ CORP,100,2.00,-200.00,"
        f"0.00,-200.00,{cur},Trades,99900001,Margin\n"
        f"2024-03-01,2024-03-01,TF6,ZZQ,ZZQ CORP TRANSFER OUT,-100,0.00,"
        f"0.00,0.00,0.00,{cur},Transfers,99900001,Margin\n")
    (root / "inputs" / "qb" / "questrade_2024.csv").write_text(
        _QH + f"{in_date},{in_date},TF6,ZZQ,ZZQ CORP TRANSFER BOOK VALUE "
        f"250.00,100,0.00,0.00,0.00,0.00,{cur},Transfers,99900002,Margin\n"
        f"2024-06-03,2024-06-04,Sell,ZZQ,ZZQ CORP,-100,3.00,300.00,0.00,"
        f"300.00,{cur},Trades,99900002,Margin\n")
    if notown:
        (root / "inputs" / "qb" / "notown.tt").write_text(notown)
    return root
