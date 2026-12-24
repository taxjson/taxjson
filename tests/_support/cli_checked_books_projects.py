"""Shared test helpers: the projects on which every command whose
BOOKS_STATE entry is not NONE runs under the open tracer (backlog
TJ-5850), each holding what the commands' readers look for; and the
record of a full run for a project whose work/ a test wrote by hand
(`record_full_run`), so a write flag that refuses books older than the
inputs (backlog TJ-5854) writes from them.

Shared from: test_unchecked_commands_read_no_books,
test_map_tokens_quotes_and_linked_writes,
test_scan_stops_asking_about_unrelated_pairs,
test_symbol_collisions_never_joined
"""
import datetime
import json
from pathlib import Path

from _support.cli_command_runs import _tjs
from _support.ib_option_head import _IB_HEAD, _SYM

# A taxable account and a TFSA (made up): the taxable one's .tt trades with
# a made-up option sold in kind to the TFSA, each account's IB export stating
# the option's transfer (work/<account>_ib_transfers.json: `tjs check-tt`
# sizes the INKIND line by it), and a legacy JOURNAL line of made-up listings
# in ticker.map (`tjs format-map` reads the holdings reports for its advice).
_TOML = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
         'source_currencies = []\nprovince = "ON"\n\n'
         '[accounts.margin]\ntype = "taxable"\n\n'
         '[accounts.plan]\ntype = "sheltered"\nplan = "tfsa"\ntransfers = true\n\n'
         '[instalments]\nbasis = "current_year"\nwithheld = 0\n')
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQA.TO -5 CAD 110.00 550.00 0\n"
           f"BUYSELL 2025-01-02 09:30:00 {_SYM} 1 CAD 1 10 0 x10\n"
           f"INKIND 2025-06-03 {_SYM} -1 CAD 2 20 plan=tfsa\n")
_IB_ROWS = {"margin": "Out,Other Broker,99900002,-1,0,-20",
            "plan": "In,Other Broker,99900002,1,0,20"}
_MAP = "JOURNAL ZZQX.TO ZZQY.TO\n"
# A taxable account and a crypto one (made up), the exports shared.
_YEARS_TOML = ('[settings]\nyear = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
               'local_timezone = "America/Toronto"\n'
               'source_currencies = []\ntax_date = "settle"\nprovince = "ON"\n'
               'inputs_dir = "../inputs"\n{prior}\n'
               '[accounts.margin]\ntype = "taxable"\n\n'
               '[accounts.coins]\ntype = "taxable"\ncrypto = true\n\n'
               '[estimate]\nother_income = 50000\n\n'
               '[instalments]\nbasis = "current_year"\nwithheld = 0\n')
_YEARS_INPUTS = {
    "margin": ("BUYSELL 2023-02-01 09:30:00 ZZQC.TO 50 CAD 10.00 -500.00 0.00\n"
               "BUYSELL 2023-08-01 09:30:00 ZZQC.TO -50 CAD 10.40 520.00 0.00\n"
               "BUYSELL 2024-02-01 09:30:00 ZZQD.TO 50 CAD 10.00 -500.00 0.00\n"
               "BUYSELL 2024-08-01 09:30:00 ZZQD.TO -50 CAD 9.00 450.00 0.00\n"),
    "coins": ("BUYSELL 2023-03-01 10:00:00 ZZQK 2 CAD 100.00 -200.00 0\n"
              "BUYSELL 2023-09-01 10:00:00 ZZQK -1 CAD 120.00 120.00 0\n")}


def _prices(work: Path) -> None:
    """A made-up current price of ZZQA.TO and 300 made-up daily closes, in
    the caches the planning views read offline (work/.price_cache.json,
    work/.history_cache.json)."""
    from taxjson.lib.price_chain import HISTORY_ADJUSTED, yf_symbol_for
    (work / ".price_cache.json").write_text(json.dumps({"ZZQA.TO": {
        "price": 10, "currency": "CAD", "quote_symbol": "ZZQA.TO",
        "asof": datetime.date.today().isoformat()}}), encoding="utf-8")
    day, days = datetime.date.today(), []
    while len(days) < 300:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= datetime.timedelta(days=1)
    days.reverse()
    bars = [[d, 100.0 + (i % 7) * 0.5, 101.0 + (i % 7) * 0.5, 99.0 + (i % 7) * 0.5, 10000.0]
            for i, d in enumerate(days)]
    quote = yf_symbol_for("ZZQA.TO")
    (work / ".history_cache.json").write_text(json.dumps({f"ZZQA.TO|{quote}": {
        "quote_symbol": quote, "fetched": days[-1], "source": "yfinance", "currency": "CAD",
        "unit": "provider", "adjusted": HISTORY_ADJUSTED, "start": days[0], "bars": bars}}),
        encoding="utf-8")


def record_full_run(root: Path) -> None:
    """Record a full `tjs run` of `root`'s inputs as they are now, by the
    running taxjson: the record the run writes when it ends
    (lib/checklist `record_input_fingerprint`, with the package's code),
    for a project whose books in work/ a test wrote by hand. The books'
    check (cli/books_checks `_books_older_than_inputs`) then reads them as
    current, as after a run."""
    from taxjson.lib import checklist as CL
    from taxjson.pipeline.config import load_config
    from taxjson.pipeline.freshness import package_fingerprint
    CL.record_input_fingerprint(root, load_config(root), code=package_fingerprint())


def checked_project(root: Path) -> Path:
    """`root`: the project of `_TOML`, run twice with its IB exports and
    the JOURNAL map in place (the second keeps the first's reports for
    `tjs compare`), made-up prices in its caches; then a made-up slip file
    and an empty folder of CRA PDFs beside them."""
    for acct, row in _IB_ROWS.items():
        (root / "inputs" / acct).mkdir(parents=True)
        (root / "inputs" / acct / "ib.csv").write_text(
            _IB_HEAD + "Transfers,Data,Equity and Index Options,CAD,SYN 19DEC25 10 C,"
            f"2025-06-03,ACATS,{row},0,0,\n", encoding="utf-8")
    (root / "taxjson.toml").write_text(_TOML, encoding="utf-8")
    (root / "inputs" / "margin" / "trades.tt").write_text(_TRADES, encoding="utf-8")
    (root / "ticker.map").write_text(_MAP, encoding="utf-8")
    for _ in range(2):
        r = _tjs(root, "run", "--no-input")
        assert r.returncode == 0, r.stderr[-3000:]
    _prices(root / "work")
    (root / "slips.csv").write_text("symbol,quantity,proceeds\nZZQA.TO,5,550\n",
                                    encoding="utf-8")
    (root / "cra").mkdir()
    return root


def checked_years(top: Path) -> Path:
    """`top`: `_YEARS_INPUTS` shared by the year folders 2023 (run and
    closed: its inputs frozen, the crypto account's with them) and 2024
    (its prior_year_record 2023's lock, run)."""
    for acct, text in _YEARS_INPUTS.items():
        (top / "inputs" / acct).mkdir(parents=True)
        (top / "inputs" / acct / "t.tt").write_text(text, encoding="utf-8")
    for year in (2023, 2024):
        (top / str(year)).mkdir()
        prior = f'prior_year_record = "../{year - 1}/filed/{year - 1}.json"\n' \
            if year > 2023 else ""
        (top / str(year) / "taxjson.toml").write_text(
            _YEARS_TOML.format(year=year, prior=prior), encoding="utf-8")
        for argv in (("run", "--no-input"),) + ((("close-year", "--yes"),)
                                                 if year == 2023 else ()):
            r = _tjs(top / str(year), *argv)
            assert r.returncode == 0, (year, argv, r.stderr[-3000:])
    return top
