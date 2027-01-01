"""Shared test helpers: one account's downloads (name -> text) through the
parse, the merge and the duplicate-rows rule, in process, and the gains of
one country on the rows kept (TJ-6290, TJ-1270).
"""
import contextlib
import io
import itertools
import tempfile
from pathlib import Path

from _support.cli_inproc import tool_inproc

QT_HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,"
           "Gross Amount,Commission,Net Amount,Currency,Account #,Activity Type,Account Type\n")


def qt_trade(day, qty, price, sym="ZYQ.TO", account="99900099"):
    """A Questrade trade row (the export prints no clock)."""
    money = -qty * price
    return (f"{day} 12:00:00 AM,{day} 12:00:00 AM,{'Buy' if qty > 0 else 'Sell'},{sym},"
            f"{sym[:3]} CORP,{qty},{price:.2f},{money:.2f},0.00,{money:.2f},CAD,{account},"
            f"Trades,Individual\n")


WB_HEAD = ('Webull Securities (Canada) Ltd.\nAccount Number: 99900909\n\n"Currency","Date",'
           '"Action Code","Symbol","Security Description","Type Code","Quantity","Price",'
           '"Proceeds"\n')


def wb_trade(day, qty, price, sym="ZYQ"):
    """A Webull trade row (the export prints no clock and lists each
    security apart)."""
    money = f"{abs(qty * price):.2f}"
    return (f'CAD,{day[8:]}-{day[5:7]}-{day[:4]},{"BUY" if qty > 0 else "SELL"},@{sym},{sym} INC,'
            f'EQ,{abs(qty)},{price:.2f},{f"({money})" if qty > 0 else money}\n')


# The generic importer's mapping of GENERIC_HEAD: it names no account column.
GENERIC_HEAD = "Date,Type,Symbol,Quantity,Price,Amount,Currency\n"
GENERIC_MAP = ('[columns]\ndate="Date"\naction="Type"\nsymbol="Symbol"\nquantity="Quantity"\n'
               'price="Price"\namount="Amount"\ncurrency="Currency"\n'
               '[formats]\ndate="%Y-%m-%d"\n[actions]\n"BUY"="buy"\n"SELL"="sell"\n')


def generic_trade(day, qty, price, sym="ZYQ.TO"):
    """A trade row of an export that states no account number."""
    return (f"{day},{'BUY' if qty > 0 else 'SELL'},{sym},{abs(qty)},{price:.2f},"
            f"{-qty * price:.2f},CAD\n")


def _parsed(folder, broker, files, country="canada"):
    from taxjson.bin import taxjson_brokerage
    paths = []
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
        if name.endswith(".csv"):       # (not a generic mapping's .toml)
            paths.append(str(folder / name))
    code, out, err = tool_inproc(
        taxjson_brokerage.main,
        ["--brokerage", broker, "--country", country, "--account", "margin", *sorted(paths)],
        prog="taxjson-brokerage", env={"TAXJSON_LOCAL_TZ": "America/Toronto"})
    if code:
        raise AssertionError(err)
    (folder / "parsed.json").write_text(out, encoding="utf-8")
    return str(folder / "parsed.json")


def booked(*exports, crypto=False, country="canada", ticker_map=""):
    """(the rows booked, the ATTENTION lines) of `exports`, each (broker,
    {file name: text}): the brokers in the order given, as a run's.
    `ticker_map`: the text of the ticker.map a merge of shares applies."""
    from taxjson.bin import taxjson_merge, taxjson_merge2, taxjson_sort
    from taxjson.lib.tx_load import load_transactions
    with tempfile.TemporaryDirectory() as td:
        parsed = []
        for n, (broker, files) in enumerate(exports):
            folder = Path(td) / str(n)
            folder.mkdir()
            parsed.append(_parsed(folder, broker, files, country))
        if crypto:
            code, out, err = tool_inproc(taxjson_merge.main, parsed, prog="taxjson-merge")
            merged = Path(td) / "merged.json"
            merged.write_text(out, encoding="utf-8")
            code, out, err = tool_inproc(taxjson_sort.main, ["--dedup", str(merged)],
                                         prog="taxjson-sort")
        else:
            mapped = []
            if ticker_map:
                (Path(td) / "ticker.map").write_text(ticker_map, encoding="utf-8")
                mapped = ["--map", str(Path(td) / "ticker.map")]
            code, out, err = tool_inproc(
                taxjson_merge2.main,
                ["--sort", "--dedup", "--country", country, *mapped, *parsed],
                prog="taxjson-merge2")
        if code:
            raise AssertionError(err)
        (Path(td) / "out.json").write_text(out, encoding="utf-8")
        rows = load_transactions(Path(td) / "out.json")
    return rows, [ln for ln in err.splitlines() if "ATTENTION" in ln]


def gains(rows, country="canada", year=2025):
    """The gains report of the rows booked, one taxable account's."""
    from taxjson.lib.pipeline import GainsRequest, run_gains
    with contextlib.redirect_stderr(io.StringIO()):
        return run_gains(list(rows), [], [], unconverged="caller",
                         req=GainsRequest(country=country, taxable=True, year=year))


def gain(rows, country="canada", year=2025):
    return round(gains(rows, country, year)["summary"]["total_gain"], 2)


def every_naming(texts, broker="questrade", country="canada", ticker_map=""):
    """`booked` of the downloads `texts` under names in every order."""
    mapping = {"generic.toml": GENERIC_MAP} if broker == "generic" else {}
    for order in itertools.permutations(range(len(texts))):
        yield booked((broker, {**mapping, **{f"{broker}_{'abcdef'[place]}.csv": texts[i]
                                             for place, i in enumerate(order)}}), country=country,
                     ticker_map=ticker_map)
