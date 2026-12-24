"""Shared test helpers: the made-up projects tests/test_json_contract.py (6)
runs for the `--json` keys no golden view prints.

A golden view prints what its book's data gives: no golden book names T5
box 18 entries ([[capital_gains_dividends]]), closes a year that records
them, or runs a view on books a step damaged. Each project here does, so
the keys only those give (`tjs sum --json`'s `capital_gains_dividends`,
the key schema 2 is about; `tjs years --json`'s; a degraded document's) are
recorded beside the views' (backlog TJ-5695). PROJECTS: {name: (its files
{path: text}, the folder its commands run in, its steps)}, each step after
`tjs run --no-input`, in order: a `tjs` command line that writes or rebuilds
(close-year, run: it must succeed), {"argv": a `tjs` command line with
--json, "exit": its exit code} or {"tool": a taxjson.bin module, "argv": ...,
"exit": ...} (a tool's own document), {"remove": path} or {"write": path,
"text": ...} (a damage the next steps run on, or a file for clean to leave), or
{"substitute": path, "pattern": a regex, "with": text} (one match of a file
replaced: a report's validation line made an ERROR).
A --json step records its exit code, which the test holds as it holds the
keys: half of the contract (the re-read of 2026-12-05, its fourth finding).
The fewest projects that reach the keys: one, each state a step of it (and
`two`, for the keys only books of two projects give),
stale books too (work/box18.json removed: the views that warn print their
documents without a box 18 part, `box18_split` saying why, TJ-5722; the
filing commands refuse), then a run that rebuilds them. Two outputs no
golden view prints are recorded here too: tax-logic (its document's size
kept it out of a book) and clean (it removes what a book compares), each as
the last steps; and before them the pending elections with a saved
election of another country's rules (`wrong_country`'s items: every
golden view prints the list empty).

All data is made up: tickers, account numbers (the PII check's synthetic
form) and amounts under 1,000.
"""

from taxjson.lib.sum_lines import errors_line

_HEADER = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,"
           "Price,Gross Amount,Commission,Net Amount,Currency,Account #,"
           "Activity Type,Account Type\n")
_DESC = "ZZS SPLIT CORP CL A"
_ACCOUNTS = {"margin": "99900099", "cash": "99909900"}


def _trade(day: str, action: str, qty: int, price: float, acct: str,
           symbol: str = "ZZS.TO", year: int = 2025) -> str:
    gross = -qty * price if action == "Buy" else qty * price
    return (f"{year}-{day} 09:30:00 AM,{year}-{day} 12:00:00 AM,{action},{symbol},"
            f"{_DESC} WE ACTED AS AGENT,{qty if action == 'Buy' else -qty},"
            f"{price:.2f},{gross:.2f},0.00,{gross:.2f},CAD,{_ACCOUNTS[acct]},Trades,"
            f"Individual margin")


def _div(day: str, amount: float, acct: str) -> str:
    return (f"2025-{day} 12:00:00 AM,2025-{day} 12:00:00 AM,DIV,ZZS.TO,"
            f"{_DESC} DIV ON 100 SHS,0,0.00,0.00,0.00,{amount:.2f},CAD,"
            f"{_ACCOUNTS[acct]},Dividends,Individual margin")


# A year folder (2025/, as `tjs years` reads one): margin's Mar-10 payment
# and 25.00 of its Apr-10 one are box 18 (85.00); cash's payment of the same
# day stays a dividend, but its slip has a box 18 line no entry names (a
# suggestion). Then the lock records the box 18, a native book goes and the
# lock is damaged.
_BOX18_FILES = {
    "2025/taxjson.toml":
        '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
        'source_currencies = []\nprovince = "ON"\n'
        '[accounts.margin]\ntype = "taxable"\n[accounts.cash]\ntype = "taxable"\n'
        '\n[[capital_gains_dividends]]\naccount = "margin"\namount  = "all"\n'
        'date    = 2025-03-10\nsymbol  = "ZZS.TO"\n'
        '\n[[capital_gains_dividends]]\naccount = "margin"\namount  = 25.00\n'
        'date    = 2025-04-10\nsymbol  = "ZZS.TO"\n',
    "2025/inputs/margin/questrade.csv": _HEADER + "\n".join([
        _trade("01-03", "Buy", 100, 5.0, "margin"), _div("03-10", 60.0, "margin"),
        _div("04-10", 40.0, "margin"), _trade("06-02", "Sell", 100, 5.5, "margin")]) + "\n",
    # cash's 2024 round trip in ZZT.TO: a sale of another year, which
    # `tjs audit --all-years` re-runs and cannot tie to 2025's gains files
    # (its tie-out `out_of_scope`).
    "2025/inputs/cash/questrade.csv": _HEADER + "\n".join([
        _trade("03-04", "Buy", 20, 4.0, "cash", "ZZT.TO", 2024),
        _trade("06-03", "Sell", 20, 4.5, "cash", "ZZT.TO", 2024),
        _trade("01-06", "Buy", 50, 5.0, "cash"), _div("03-10", 30.0, "cash")]) + "\n",
    "2025/inputs/slips/slips.toml":
        'year = 2025\n\n'
        '[[slip]]\ntype = "T5"\nissuer = "Sample Securities"\naccount = "margin"\n'
        'currency = "CAD"\n[slip.boxes]\n24 = 15.00\n18 = 85.00\n\n'
        '[[slip.line]]\nsymbol = "ZZS.TO"\nbox = "18"\namount = 85.00\n\n'
        '[[slip]]\ntype = "T5"\nissuer = "Sample Securities"\naccount = "cash"\n'
        'currency = "CAD"\n[slip.boxes]\n24 = 20.00\n18 = 10.00\n\n'
        '[[slip.line]]\nsymbol = "ZZS.TO"\nbox = "18"\namount = 10.00\n',
}

# The validation line of a report, and the same report counting one ERROR
# (lib/sum_lines `errors_line`), for a `substitute` step.
_VALIDATED = r"OK: <merged>: \d+ transactions validated\."
_ONE_ERROR = errors_line(1, 1)
# The documents of the commands that read the books, printed over that
# problem, one step each (the views and the two filing commands it does not
# stop).
_STALE_VIEWS = ("sum", "estimate", "audit", "check-dates", "dil all", "dil-sum", "divs all",
                "events all", "fees all", "journals", "leaps all", "losers", "renames",
                "roc all", "roc-sum", "shares", "splits", "staking all", "staking-sum",
                "ticker-map --suggest", "tips", "trades all", "transfers", "wash-radar",
                "win-rates", "winners", "rebuy --date 2025-06-16", "div-estimate --date 2025-12-31")


def _json(argv: str, code: int) -> dict:
    """A --json step and the exit code it ends with."""
    return {"argv": argv, "exit": code}


_BOX18_STEPS = (
    _json("sum --json", 0),
    _json("estimate --json", 0),
    _json("divs-sum --json", 0),
    _json("carryover --json", 0),
    _json("plot-tax --json", 0),
    # (exit 1: cash's slip has a box 18 line no entry names, a finding)
    _json("slip-audit --json", 1),
    _json("audit --all-years --json", 0),
    {"tool": "taxjson_sum_gains",
     "argv": "--country canada --json --box18 work/box18.json --account margin "
             "work/margin_gains.json", "exit": 0},
    {"tool": "taxjson_sum_income",
     "argv": "--year 2025 --country canada --json --box18 work/box18.json --account margin "
             "--gains work/margin_gains.json work/margin_base.json", "exit": 0},
    # Stale books: the run's box 18 split gone. The views that warn print
    # their documents at their usual exit, without a box 18 part, and say so
    # (`box18_split`, TJ-5722); the filing commands refuse, nothing on stdout.
    {"remove": "work/box18.json"},
    _json("divs-sum --json", 0),
    _json("plot-tax --json", 0),
    _json("slip-audit --json", 1),
    _json("sum --json", 1),
    _json("estimate --json", 1),
    _json("carryover --json", 1),
    # A snapshot of those books records their state, and the checklist's
    # run-clean step lists their problems, each an object (TJ-5870, TJ-5872:
    # no golden book is stale, so no view printed either's items).
    _json("compare --save zzstale --json", 0),
    _json("checklist --run --json", 1),
    # ...rebuilt: the steps after read clean books. The snapshot says what
    # it recorded (`books_before`, its problems); the run's own previous
    # reports recorded nothing (null).
    "run --no-input",
    _json("compare zzstale --json", 0),
    _json("compare --json", 0),
    # A problem the refusals do not cover: a validation ERROR in the last
    # run's reports. The filing commands print their documents over it, its
    # `run-state` issue in `readiness`, and every view its warning: each
    # document's `books_state.problems` items are recorded (since TJ-4377 no
    # golden view holds one: the review of 2026-12-10). Then rebuilt.
    {"write": "notes/zzslips.csv", "text": "symbol,proceeds\nZZS.TO,550\n"},
    {"write": "notes/zzholdings.toml",
     "text": 'date = "2025-12-31"\n[[holding]]\nsymbol = "ZZS.TO"\nquantity = 0\n'
             'currency = "CAD"\ntotal_cost = 0\n'},
    {"substitute": "reports/margin.sum", "pattern": _VALIDATED, "with": _ONE_ERROR},
    *(_json(f"{view} --json", 0) for view in _STALE_VIEWS),
    _json("reconcile-slips notes/zzslips.csv --json", 0),
    _json("sanity margin=notes/zzholdings.toml --json", 0),
    "run --no-input",
    "close-year --yes",
    _json("years --json", 0),
    # A native book gone: slip-audit leaves that account uncompared, said.
    {"remove": "work/cash_raw.json"},
    _json("slip-audit --json", 1),
    # A base book gone: carryover refuses, nothing on stdout (TJ-5617: it
    # gave `missing_books` under the same number).
    {"remove": "work/margin_base.json"},
    _json("carryover --json", 2),
    # ...and find-missing-history names it not checked (exit 1, its
    # document still printed); a line whose purchase is in the books is
    # STALE.
    _json("find-missing-history --json", 1),
    {"write": "inputs/cash/missing_history.tt", "text": "OPENING 2024-12-31 ZZS.TO 10 cost=unknown\n"},
    _json("find-missing-history --json", 1),
    # A damaged lock: years names it.
    {"write": "filed/2025.json", "text": "{"},
    _json("years --json", 0),
    _json("tax-logic --json", 0),
    # A saved election of another country's rules (the US §355 one, in
    # this Canadian project): `tjs elections --pending --json` lists it
    # under `wrong_country`, a key it prints for none too ([] in every
    # other view, so its items' keys are recorded here). After the last
    # run: `tjs run` stops on such an election.
    {"write": "inputs/cash/elections.json",
     "text": '{"elections": {"20250410-zzs-zzu-0001": {"election": "tax_free_355", '
             '"hints": {}, "summary": "a made-up spin-off"}}}\n'},
    _json("elections --pending --json", 0),
    # What clean leaves: a file of no run's (not_written), a lock file
    # (kept), an older taxjson's export folder (stray).
    {"write": "work/notes.txt", "text": "made up\n"},
    {"write": "work/hold.lock", "text": ""},
    {"write": "export/old.txt", "text": "made up\n"},
    _json("clean --json", 0),
)

# Two projects whose books one command reads (`tjs check-tt` on a file of
# each), both stale: each problem of `books_state` says whose books it is of,
# `year` for the year folder's (2025), `project` for the other's (b: no year
# folder). No golden book holds two projects, so no view printed either key
# (backlog TJ-5879). And a year folder beside 2025 (2024) that shares its
# tobase.map and has no books: `tjs update-tobase-map --json` in 2025 reads
# the books of some of the years (`books_built` null, `books_not_built`
# naming 2024: TJ-5875; every golden book is one year).
_TWO_TOML = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
             'source_currencies = []\nprovince = "ON"\n[accounts.margin]\ntype = "taxable"\n')
_TWO_TRADES = "BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
_SHARED_TOBASE = '[settings]\ntobase_map = "../tobase.map"\n'
_TWO_FILES = {f"{d}/{rel}": text for d in ("2025", "b")
              for rel, text in (("taxjson.toml", _TWO_TOML),
                                ("inputs/margin/trades.tt", _TWO_TRADES))}
_TWO_FILES["2025/taxjson.toml"] = _TWO_TOML.replace("[settings]\n", _SHARED_TOBASE)
_TWO_FILES["2024/taxjson.toml"] = _TWO_TOML.replace("[settings]\n", _SHARED_TOBASE).replace(
    "year = 2025", "year = 2024")
_TWO_STEPS = (
    _json("update-tobase-map --json", 0),
    "-C ../b run --no-input",
    {"write": "inputs/margin/trades.tt", "text": _TWO_TRADES.replace("-1000.00", "-1001.00")},
    {"write": "../b/inputs/margin/trades.tt",
     "text": _TWO_TRADES.replace("-1000.00", "-1001.00")},
    _json("check-tt inputs/margin/trades.tt ../b/inputs/margin/trades.tt --json", 0),
)

PROJECTS = {"box18": (_BOX18_FILES, "2025", _BOX18_STEPS),
            "two": (_TWO_FILES, "2025", _TWO_STEPS)}
