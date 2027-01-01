"""Shared test helpers: one Coinbase account's rows written in several
export layouts, and what the parse, the duplicate-rows rule and the cash
ledger make of the exports together (TJ-6376, TJ-6462).
"""
import csv
import io
import json
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

from _support.cli_inproc import tool_inproc

COLS = {"id": "ID", "ts": "Timestamp", "type": "Transaction Type", "asset": "Asset",
        "qty": "Quantity Transacted", "cur": "Price Currency", "price": "Price at Transaction",
        "sub": "Subtotal", "total": "Total (inclusive of fees and/or spread)",
        "fee": "Fees and/or Spread", "notes": "Notes"}
NEW = tuple(COLS)                               # every column, the ID first
OLD = tuple(c for c in NEW if c != "id")        # no ID column
MIXED = ("ts", "type", "asset", "qty", "cur", "price", "fee", "total", "sub", "notes", "id")


def cb_row(rid, ts, typ, asset, qty, sub, fee="0", total=None, notes="", cur="CAD", price=None):
    """One row as a dict: a Buy's Total the Subtotal plus the fee, a Sell's
    less it, unless given."""
    sub_, fee_ = float(sub), float(fee)
    if total is None:
        total = f"{sub_ - fee_ if typ.endswith('Sell') else sub_ + fee_:.2f}"
    if price is None:
        price = f"{abs(sub_ / float(qty)):.2f}" if float(qty) else ""
    return dict(id=rid, ts=ts, type=typ, asset=asset, qty=str(qty), cur=cur, price=price,
                sub=str(sub), total=total, fee=str(fee), notes=notes)


def export(rows, cols=NEW, iso=False, names=None):
    """The rows as an export of the columns `cols`, in their order; `iso`:
    the timestamps as 2025-01-10T15:00:00Z; `names`: other header words."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow([{**COLS, **(names or {})}[c] for c in cols])
    for r in rows:
        r = dict(r, ts=r["ts"].replace(" ", "T") + "Z" if iso else r["ts"] + " UTC")
        w.writerow([r[c] for c in cols])
    return out.getvalue()


def parse_exports(files, country="canada", rate=None):
    """taxjson-brokerage over `files` ({name: text}), one account's: its
    exit code, its stderr, the rows the duplicate-rows rule keeps (and its
    lines), the transfer evidence, each file's cash events. `rate`: a flat
    USD to CAD rate for the parse."""
    from taxjson.bin import taxjson_brokerage
    from taxjson.bin.taxjson_sort import plan_dedup
    from taxjson.lib.brokerages._crypto_common import set_depeg_rates
    set_depeg_rates(None, None)     # not the last parse's: this process is not a new one
    with tempfile.TemporaryDirectory() as td:
        paths = [str(Path(td) / n) for n in files]
        for name, text in files.items():
            (Path(td) / name).write_text(text, encoding="utf-8")
        side, cash = Path(td) / "side.json", Path(td) / "cash.json"
        argv = ["taxjson-brokerage", "--brokerage", "coinbase", "--country", country,
                "--account", "cb", "--transfers-out", str(side), "--cash-out", str(cash)]
        if rate:
            days = sorted({d for text in files.values()
                           for d in re.findall(r"\b20\d\d-\d\d-\d\d\b", text)})
            rates = Path(td) / "to_base.csv"
            rates.write_text("".join(f"{d} 00:00:00 USD CAD {rate} test\n" for d in days))
            argv += ["--rates", str(rates)]
        code, out, err = tool_inproc(taxjson_brokerage.main, argv[1:] + paths, prog=argv[0],
                                     env={"TAXJSON_LOCAL_TZ": "America/Toronto"})
        got = SimpleNamespace(code=code, err=err, rows=[], said=[], sent=[], cash=[])
        if code:
            return got
        rows = json.loads(out)["transactions"]
        plan = plan_dedup(rows)
        got.rows, got.said = [rows[i] for i in plan.keep], plan.attention
        got.sent = json.loads(side.read_text())["transactions"]
        for f in json.loads(cash.read_text())["files"]:
            got.cash += [dict(e, label="cb", broker="coinbase", book="cb/coinbase", file=f["file"],
                              **({"_span": tuple(f["span"])} if f.get("span") else {}))
                         for e in f["events"]]
        return got


def cash_kept(got):
    """The amounts of the cash events the ledger keeps of a parse."""
    from taxjson.lib.cash_events import dedup_across_files
    return sorted(e["amount"] for e in dedup_across_files(got.cash) if "amount" in e)
