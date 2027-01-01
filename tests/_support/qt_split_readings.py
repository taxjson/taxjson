"""Shared test helpers: Questrade exports with split rows under a bare
symbol, the books `tjs run` makes of them in this process, and what the
second reading of those rows says (lib/questrade_split_readings, tax-logic
CA-XLIST-02 / US-XLIST-02; backlog TJ-5947, TJ-6260, TJ-5948, TJ-6303,
TJ-6304).

The books stay as the parse books the rows; the merge reads the rows a
second time on a copy and writes its findings beside the books
(work/<account>_split_findings.state); the run says them as Warnings
where they fit another reading. The figures a test asserts are the books'
(as before); the text it asserts is the Warning's (lib/questrade_split_readings
`said`).

Synthetic data only: made-up tickers (SYQ, SAMPLF, ZZQ, WVX) and account
ids (99900001, 99900002), amounts under 1,000.
"""
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from _support.cli_inproc import inproc, inproc_let_go
from _tmpfiles import private_dir

HEAD = ('Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,'
        'Gross Amount,Commission,Net Amount,Currency,Activity Type,Account #,Account Type')
A1, A2 = '99900001', '99900002'
US, CA = 'SYQ CORP', 'SYQ MINES LTD'
FUND = 'SAMPLF US DOLLAR FUND'
# The marked line the merge writes in the base books' .diag where its findings
# file cannot be written (lib/stage_msg SPLIT_READING).
MARK = "warning: ATTENTION: [end of run] split: "


def qt(day, action, sym, desc, qty, net, cur, kind, acct=A1, gross=None):
    """One Questrade export row; a trade's Price its Gross Amount per share."""
    g = net if gross is None else gross
    price = abs(float(g) / float(qty)) if float(qty) and float(g) else 0.0
    return (f'{day},{day},{action},{sym},"{desc}",{qty},{price:.4f},{g},0.00,{net},{cur},'
            f'{kind},{acct},Margin')


def buy(day, sym, name, n, cur, px=10, acct=A1, fx=False):
    """A purchase of `n` at `px`; `fx`: a US security bought from the CAD side
    (Questrade's EXCHANGE RATE row)."""
    if fx:
        return qt(day, 'Buy', sym, f'{name} WE ACTED AS AGENT EXCHANGE RATE 1.40', f'{n:g}',
                  f'-{n * px * 1.4:.2f}', 'CAD', 'Trades', acct, gross=f'-{n * px:.2f}')
    return qt(day, 'Buy', sym, f'{name} WE ACTED AS AGENT', f'{n:g}', f'-{n * px:.2f}', cur,
              'Trades', acct)


def sell(day, sym, name, n, cur, px=12, acct=A1):
    return qt(day, 'Sell', sym, f'{name} WE ACTED AS AGENT', str(-n), f'{n * px:.2f}', cur,
              'Trades', acct)


def split(day, sym, name, on, rec, cur, acct=A1):
    """A split row: "<name> STK SPLIT ON <on> SHS", `rec` units received."""
    return qt(day, 'DIS', sym, f'{name} STK SPLIT ON {on:g} SHS', f'{rec:g}', '0.00', cur,
              'Dividends', acct)


def journal(day, sym, name, n, src='CAD', dst='USD', acct=A1, sym_in=None):
    """A BRW currency journal's two legs."""
    return [qt(day, 'BRW', sym, f'{name} JOURNAL POSITION TO {dst}', f'-{n}', '0.00', src,
               'Other', acct),
            qt(day, 'BRW', sym_in or sym, f'{name} JOURNAL POSITION FROM {src}', f'{n}', '0.00',
               dst, 'Other', acct)]


def tt_buy(day, sym, n, cur, px=10):
    """A start file's purchase line."""
    return f"BUYSELL {day} 10:00:00 {sym} {n} {cur} {px} -{n * px} 0"


def webull(rows, acct='99900909') -> str:
    """A Webull Canada statement of (currency, 'dd-mm-yyyy', 'BUY' | 'SELL',
    symbol, name, quantity, price) rows: another broker's export beside the
    Questrade one."""
    out = ["Webull Securities (Canada) Ltd.", "Synthetic Statement", f"Account Number: {acct}",
           "Date Range: January 1 2024 - December 31 2025", "",
           '"Currency","Date","Action Code","Symbol","Security Description","Type Code",'
           '"Quantity","Price","Proceeds"']
    for cur, day, act, sym, name, qty, px in rows:
        amt = f"{qty * px:.2f}"
        out.append(f'{cur},{day},{act},@{sym},{name},EQ,{qty:g},{px:.2f},'
                   + (f'"({amt})"' if act == 'BUY' else f'"{amt}"'))
    return "\n".join(out) + "\n"


@dataclass
class Books:
    """One run: its exit code, the console, the base books' .diag, the units
    held per symbol, the base books' SPLIT rows (date, symbol, ratio), `tjs
    sum --json`, the findings said of the account (lib/questrade_split_readings
    `said`: (account, headline, detail)), and the project's root while the
    caller keeps it."""
    rc: int
    console: str
    diag: str
    held: Dict[str, float]
    splits: List[tuple]
    summary: dict
    found: List[tuple]
    # The split rows the parse wrote evidence for (None: no evidence file,
    # as before the check).
    evidence: Optional[int] = None
    # Whether the merge wrote its findings file.
    findings_file: bool = False
    root: Optional[Path] = None

    def readings(self) -> List[str]:
        """The second reading's headlines, in order: the findings', then a
        line the merge could only leave in the .diag."""
        return [h for _a, h, _d in self.found] + [
            ln[len(MARK):] for ln in self.diag.splitlines() if ln.startswith(MARK)]

    def said(self, headline_part: str) -> List[str]:
        """The headline holding `headline_part` and its detail lines."""
        for _a, h, d in self.found:
            if headline_part in h:
                return [h] + list(d)
        return []


def project(country: str = "canada", at: Optional[Path] = None,
            accounts: Optional[Dict[str, str]] = None) -> Path:
    """A project of `accounts` ({name: type}; one taxable account `margin`
    by default), its folders owner-only; `at`: made again at that path (an
    earlier project there removed), so two runs a test compares write the
    same paths."""
    cur, src = ("CAD", "USD") if country == "canada" else ("USD", "CAD")
    tz = "America/Toronto" if country == "canada" else "America/New_York"
    if at is not None:
        shutil.rmtree(at, ignore_errors=True)
    root = at or Path(private_dir("qt-split-readings-")) / "proj"
    accounts = accounts or {"margin": "taxable"}
    for a in accounts:
        (root / "inputs" / a).mkdir(parents=True, mode=0o700)
    root.chmod(0o700)
    (root / "inputs").chmod(0o700)
    (root / "taxjson.toml").write_text(
        f'[settings]\ncountry = "{country}"\nlocal_timezone = "{tz}"\ntax_date = "settle"\n'
        f'year = 2025\nbase_currency = "{cur}"\nsource_currencies = ["{src}"]\n'
        + "".join(f'\n[accounts.{a}]\ntype = "{t}"\n' for a, t in accounts.items()))
    (root / "ticker.map").write_text("")
    return root


def write(root: Path, rows, *, tt=None, ticker_map="", account: str = "margin") -> None:
    """`rows` as inputs/<account>/questrade_2025.csv, `tt` (lines) as its
    start.tt, `ticker_map` as ticker.map."""
    (root / "inputs" / account / "questrade_2025.csv").write_text(
        HEAD + "\n" + "\n".join(rows) + "\n")
    if tt:
        (root / "inputs" / account / "start.tt").write_text("\n".join(tt) + "\n")
    (root / "ticker.map").write_text(ticker_map)


def books(root: Path, *run_args, account: str = "margin") -> Books:
    """`tjs run --no-input` (and `run_args`) on the project, then `tjs list
    ACCOUNT --json` and `tjs sum --json`."""
    rc, out, err = inproc_let_go(root, "run", "--no-input", *run_args)
    diag_p = root / "work" / f"{account}_base.json.diag"
    diag = diag_p.read_text(errors="replace") if diag_p.exists() else ""
    held: Dict[str, float] = {}
    c, text, _e = inproc(root, "list", account, "--json")
    if c == 0:
        for r in json.loads(text)["rows"]:
            if abs(r["qty"]) > 1e-9:
                held[r["symbol"]] = r["qty"]
    c, text, _e = inproc(root, "sum", "--json")
    summary = json.loads(text) if text.strip().startswith("{") else {}
    splits = []
    base = root / "work" / f"{account}_base.json"
    if base.exists():
        for t in json.loads(base.read_text())["transactions"]:
            if t.get("action") == "SPLIT":
                splits.append((t["date"], t["symbol"], round(t["quantity"], 6)))
    import tomllib
    from taxjson.lib.questrade_split_readings import said
    accts = tomllib.loads((root / "taxjson.toml").read_text())["accounts"]
    found = said(root / "work", [account],
                 [a for a, c in accts.items() if c.get("type") == "taxable"])
    ev = root / "work" / f"{account}_questrade_split_evidence.state"
    try:
        evidence: Optional[int] = sum(1 for r in json.loads(ev.read_text())["rows"]
                                      if r.get("evidence"))
    except (OSError, ValueError, KeyError, TypeError):   # (none, or a cut file a test made)
        evidence = None
    return Books(rc, out + err, diag, held, sorted(splits), summary, found, evidence,
                 (root / "work" / f"{account}_split_findings.state").exists(), root)


def run_books(rows, *, tt=None, ticker_map="", country="canada", run_args=(),
              keep: bool = False) -> Books:
    """A new project of `rows` (and `tt`, `ticker_map`), run once. `keep`:
    the project stays for the caller (Books.root; `drop` removes it)."""
    root = project(country)
    write(root, rows, tt=tt, ticker_map=ticker_map)
    try:
        return books(root, *run_args)
    finally:
        if not keep:
            drop(root)


def drop(root: Optional[Path]) -> None:
    if root is not None:
        shutil.rmtree(root.parent, ignore_errors=True)


# The time a file was written (a report's "generated_at", a trace's "# generated"): the one
# part two runs of one book differ in.
_STAMP = re.compile(rb'(generated_at\s*=\s*|"generated_at":\s*"|# generated\s+|Generated:\s+)'
                    rb'[^\n"]*')


def work_files(root: Path, skip=("run_summary.json",)) -> Dict[str, bytes]:
    """Every file under work/ and reports/, its time stamps masked, but the
    run's records (work/.deps: the files' mtimes; work/.files_written: their
    hashes, times and all), the closing list's
    summary (its Warnings) and the check's own files (the parse's evidence,
    the merge's findings): the .diag and .sum files are the base's."""
    out: Dict[str, bytes] = {}
    for top in ("work", "reports"):
        for p in sorted((root / top).rglob("*")) if (root / top).is_dir() else []:
            rel = str(p.relative_to(root))
            if (p.is_dir() or "/.deps/" in "/" + rel or p.name == ".files_written"
                    or rel.endswith(skip)):
                continue
            if "split_evidence" in p.name or "split_findings" in p.name:
                continue
            out[rel] = _STAMP.sub(rb"\1<time>", p.read_bytes())
    return out
