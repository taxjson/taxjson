#!/usr/bin/env python3
"""taxjson-missing-history - find stocks with missing cost-basis data.

Two ways acquisition data goes missing, both of which distort a year's gain:

  1. TRUNCATED HISTORY - the export doesn't reach back to when a position was
     opened, so the engine sees only the sale and the running share count goes
     NEGATIVE. The tell-tale sign of a missing buy.

  2. $0-COST CORP ACTION - shares received through a merger/spinoff are booked
     by the broker with value 0, so they enter the pool at a ZERO basis and
     inflate the gain when sold. These never go negative (received +N, sold
     −N), so #1 can't catch them - this is its complement.

Either way the tool splits the findings by whether they bear on a given year:

  * AFFECTS <year>   - has an in-year sale drawing on the missing basis, so it
                       distorts that year's gain. Worth fixing before you file.
  * not relevant     - the issue is confined to other years (or has since
                       resolved). Safe to ignore for <year>.

Feed it the per-account base file the pipeline already builds - the FULL
transaction history, not the year-filtered gains file:

  taxjson-missing-history --year 2025 work/margin_base.json
  taxjson-missing-history --year 2025 work/*_base.json
  taxjson-missing-history work/margin_base.json     # no year scope

To fix an AFFECTS row, add the purchase. When the broker states its cost
(IB's Basis on a sale coded C, a transfer-in's stated book value),
--write-purchases drafts the .tt lines for you to review, into a file the
run does not read (inputs/<account>/purchases_draft.tt.txt in a project):
  tjs find-missing-history --write-purchases
  # fill in each YYYY-MM-DD / COST, then rename the file to .tt
Only when a purchase cannot be recovered, open the units held before
the data at an unknown cost (a .tt line `OPENING <date> <SYMBOL> <qty>
cost=unknown`) and re-run. In a project:
  tjs find-missing-history --write-missing-history   # writes inputs/<account>/missing_history.tt
  # then prune any real shorts from it, and: tjs run
Standalone, the engine reads a project's lines:
  taxjson-gains --country canada --incomplete-history <project> ...
  (usa for a US project)
"""

import argparse
import json
import sys
from pathlib import Path

from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_OK
from taxjson.project.accounts import account_of, typed_accounts
from taxjson.lib.cli_diag import guard_main, tax_year
from taxjson.lib.tx_load import load_transactions
from taxjson.lib.missing_history import (
    detect_missing_history, assess_tax_year_relevance, detect_zero_basis_acquisitions,
    without_no_shares,
    detect_corp_action_links, detect_unbacked_covers, read_marked_closes,
    stale_missing_history_entries,
    stale_entry_message, is_registered_account, DRAFT_NAME,
    DATE_PLACEHOLDER as _PH_DATE, COST_PLACEHOLDER as _PH_COST,
)
from taxjson.lib import project_layout as _PL
from taxjson.lib.futures_prefixes import FUTURES_PREFIXES
from taxjson.lib import out as _out
from typing import Any, List, Optional
from taxjson.lib.json_contract import Said, with_said
from taxjson.lib.unbooked_rows import (documents as unbooked_documents,
                                       naming as unbooked_naming, said as unbooked_said)

# The print() calls (PLAN step 15): a message is `_out.put(S[, file=F])`
# (`_out.put("")` is `print()`); a report line, the op of a live exact
# Doc, `_out.Doc(exact=True, width_=0, live=True)` (`page.line(e)` is
# `print(e)`). _diag's print of a value not known to be a str stays.


def _diag(text, file=None):
    """A `taxjson-missing-history: <kind>: ...` message on stderr in the
    house layout (lib/out.message: the marker line, then the wrapped
    rest indented); unwrapped when captured, so the same bytes as one
    print."""
    import re
    from taxjson.lib.out import emit
    m = re.match(r"(taxjson-missing-history): (error|warning|note): (.*)\Z",
                 str(text), re.S)
    if not m:
        print(text, file=sys.stderr)
        return
    emit(m.group(2), m.group(3), prog=m.group(1))


class _Printer:
    """The report's stdout in the house layout (docs/output-style.md):
    one blank line between blocks, never two, none first; prose wrapped
    at the house width (lib/out). `quiet` (--json): nothing printed, the
    findings' document is stdout (_FOUND)."""

    def __init__(self, quiet: bool = False):
        self.started = False
        self.blank = True
        self.quiet = quiet

    def gap(self):
        if self.started and not self.blank:
            if not self.quiet:
                _out.put("")
            self.blank = True

    def line(self, text=""):
        if not self.quiet:
            page = _out.Doc(exact=True, width_=0, live=True)
            page.line(text)
        self.started = True
        self.blank = not str(text).strip()

    def para(self, text, indent="", hang=None):
        from taxjson.lib.out import wrap
        for ln in wrap(text, None, indent, hang):
            self.line(ln)

    def heading(self, text):
        self.gap()
        self.para(text, "", "  ")


_P = _Printer()

# --details (docs/output-style.md, Essentials first): the per-row reasoning,
# the fix steps and the walk-through; the default view says each in a line.
DETAILS = False

# --json: the rows the report's work-to-do sections list, by section, as
# the text prints them (`tjs find-missing-history --json`; the checklist's
# missing-history step reads them, never the text: backlog TJ-5694).
# `affects`: each row of an AFFECTS heading ({symbol, account, section:
# "truncated", "cover", "earlier_cover", "zero_cost" or "cost_row", why: "in_kind",
# "rename" or null}); `remove`, `stale`, `replaced`: the OPENING
# cost=unknown lines of the REMOVE, STALE and REPLACED headings ({symbol,
# account, where: the line's file and line, or null}); `held`: the $0-cost
# shares still held, the HELD heading's rows ({symbol, account}). A tax
# year only (--year): without one the report's sections are the history's,
# which the document has no lists for, so --json refuses it.
FOUND_KINDS = ("affects", "remove", "stale", "replaced", "held")
_FOUND: dict = {}
# The rows the run left UNBOOKED that name a listed symbol (lib/unbooked_rows):
# said before the fixes, a purchase to add among them, and in --json (TJ-6645).
_UNBOOKED: list = []


def _found(kind: str, **row) -> None:
    _FOUND.setdefault(kind, []).append(row)

# (symbol, taxable account) -> the in-kind withdrawals the run did NOT
# book (--in-kind: work/in_kind.json): a short they explain is not a
# purchase missing from the files (backlog TJ-0439).
_IK_W: dict = {}


# (SYMBOL, account) -> [(rename date, new symbol)]: the trades in an old
# ticker after its dated rename that no declaration resolves
# (--late-rename, lib/renames.unresolved_late): the short they make is
# not a purchase missing from the files (backlog TJ-0442).
_LATE: dict = {}


def _late_of(c):
    """The undeclared rename whose late trades make a short candidate
    go short (renamed on or before it first does): (date, new) or None."""
    ms = [x for x in _LATE.get((str(c.symbol).upper(), c.account)) or []
          if x[0] <= str(c.first_negative_date or "")[:10]]
    return ms[-1] if ms else None


def _late_line(c, late) -> str:
    d, new = late
    return (f"a trade in {c.symbol} after its rename to {new} on {d}: the "
            f"broker booked the renamed shares under the old ticker, so "
            f"the purchase is in your files. Declare it with a .tt line "
            f"(`RENAME {d} {c.symbol} {new} late=fold`; `late=separate` "
            f"when it is another security) — `tjs renames` prints "
            f"it; an older export or a BUYSELL would enter the purchase "
            f"twice.")


def _in_kind_withdrawals(path) -> dict:
    """(books' symbol, taxable account) -> [move dicts] of the in-kind
    withdrawals `path` (the run's work/in_kind.json) lists NOT booked."""
    import json as _json
    try:
        doc = _json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    out: dict = {}
    for m in (doc.get("moves") if isinstance(doc, dict) else None) or []:
        if (isinstance(m, dict) and m.get("kind") == "withdrawal"
                and not m.get("booked")):
            k = (str(m.get("key") or m.get("symbol") or ""),
                 str(m.get("taxable") or ""))
            out.setdefault(k, []).append(m)
    return out


def _in_kind_of(c):
    """The unbooked in-kind withdrawal that brought a short candidate's
    shares (dated on or before it first goes short), or None."""
    ms = [m for m in _IK_W.get((c.symbol, c.account)) or []
          if str(m.get("date") or "")[:10]
          <= str(c.first_negative_date or "")[:10]]
    return ms[-1] if ms else None


def _in_kind_line(m) -> str:
    q = m.get("quantity")
    try:
        q = f"{abs(float(q)):g} "
    except (TypeError, ValueError):
        q = ""
    return (f"the in-kind withdrawal {m.get('registered') or 'a plan'} → "
            f"{m.get('taxable')} of {q}on {m.get('date')} brought these "
            f"shares and is NOT booked: their cost is its fair market "
            f"value, not a purchase in the plan. Add the INKIND line "
            f"`tjs run --details` names for it.")


def _table(headers, rows, details=()):
    """A report table that fits the width (lib/out.fit_table): header,
    `---` rule, one row per line — whitespace-split, a row still starts
    with its symbol and account, as the checklist reads the AFFECTS and
    REMOVE sections — each followed by its indented detail lines
    (`details[i]`: a list of texts)."""
    from taxjson.lib.out import fit_table
    lines = fit_table(headers, rows, per_record=False)
    for ln in lines[:2]:
        _P.line(ln)
    for i, ln in enumerate(lines[2:]):
        _P.line(ln)
        for d in (details[i] if i < len(details) else None) or ():
            _P.para(d, "  ", "  ")


def _entry_file(e) -> str:
    """The file a missing-history entry's line is in (its `file_name`,
    `inputs/margin/hand.tt:1`, without the line number)."""
    import re as _re
    return _re.sub(r":\d+$", "", str(e.file_name))


def _entries_file(entries, mh_name: str) -> str:
    """What a REMOVE / STALE heading names: `mh_name` when every line
    is in a file of that name, the one file they are all in, else "the
    .tt file each line names" (backlog TJ-0165: a hand.tt line was
    "REMOVE from missing_history.tt")."""
    files = {_entry_file(e) for e in entries}
    if all(Path(f).name == mh_name for f in files):
        return mh_name
    if len(files) == 1:
        return next(iter(files))
    return "the .tt file each line names"


def _entry_row(e, mh_name: str) -> str:
    """A REMOVE / STALE row: SYMBOL ACCOUNT, then where its line is
    (`inputs/margin/hand.tt:1`) when known. The checklist reads the
    first two words."""
    where = str(e.file_name)
    return (f"{e.symbol} {e.account}"
            + (f"  {where}" if where and where != mh_name else ""))


def _entry_found(e, mh_name: str) -> dict:
    """A REMOVE / STALE / REPLACED row for --json, as _entry_row prints it:
    its symbol, account and line's place (null where the row names none)."""
    where = str(e.file_name)
    return {"symbol": e.symbol, "account": e.account,
            "where": where if where and where != mh_name else None}


def _json_report(args, unchecked) -> None:
    """--json: the findings' document on stdout (`tjs find-missing-history
    --json`, lib/json_contract): the year and accounts it judged, each
    FOUND_KINDS list, and `not_checked`, the inputs and accounts it could
    not read (INCOMPLETE, exit 1)."""
    from taxjson.lib.json_contract import said_by
    from taxjson.lib.json_out import SORTED, json_out
    doc = {"year": args.year, "accounts": list(args.account) if args.account else None,
           **{k: list(_FOUND.get(k) or []) for k in FOUND_KINDS},
           "unbooked_rows": unbooked_documents(_UNBOOKED), "not_checked": list(unchecked)}
    json_out(doc, schema="find-missing-history", said=said_by(args), form=SORTED)


def _act(text, cmd):
    from taxjson.lib.out import act
    return act(text, cmd)


def _load_all(paths):
    """(transactions, [paths that failed to load])."""
    txs = []
    failed = []
    for p in paths:
        try:
            txs.extend(load_transactions(Path(p)))
        except (OSError, ValueError) as e:
            _diag(f"taxjson-missing-history: error: cannot load {p}: {e}",
                  file=sys.stderr)
            failed.append(str(p))
    return txs, failed


def _is_derivative(symbol: str) -> bool:
    from taxjson.lib.option_symbols import is_option_symbol
    return (is_option_symbol(symbol or '')
            or (symbol or '').startswith(FUTURES_PREFIXES))


def _money(v) -> str:
    from taxjson.lib.out import fmt_money
    return fmt_money(v)


def _print_section(title, rows, *, show_year_cols, year=None, sizes=None,
                   affects=False):
    """`sizes`: (symbol, account) -> the run's applied-log entry
    (_opening_sizes), said under each covered pair. `affects`: an AFFECTS
    heading's rows, each recorded for --json (_FOUND) with what makes it
    short when that is no missing purchase (its detail line's)."""
    if not rows:
        return
    _P.heading(title)
    for r in rows if affects else ():
        c = r.candidate
        _found("affects", symbol=c.symbol, account=c.account, section="truncated",
               why="in_kind" if _in_kind_of(c) is not None
               else "rename" if _late_of(c) is not None else None)
    if show_year_cols:
        hdr = ["Symbol", "Account", "Cur", "PeakShort", "FirstNeg",
               "InYrSales", "InYrProceeds", "Reg"]
    else:
        hdr = ["Symbol", "Account", "Cur", "PeakShort", "FirstNeg",
               "Sales<0", "EndPos", "Reg"]
    body, details = [], []
    for r in rows:
        c = r.candidate
        body.append([c.symbol, c.account, c.currency or '?',
                     f"{c.peak_short:.4f}", c.first_negative_date,
                     str(r.in_year_dispositions),
                     _money(r.in_year_proceeds) if show_year_cols
                     else f"{c.end_position:.4f}",
                     "REG" if c.registered else ""])
        d = []
        if getattr(c, 'broker_says_closing', False):
            # (indented: a detail line, not a table row — the checklist
            # counts rows only)
            d.append("broker says closing (IB code C): the sale closed a "
                     "position bought before the data"
                     + (f" (IB Basis {c.broker_basis})" if c.broker_basis
                        else "")
                     + " — add the missing purchase; it is not a short sale"
                     + (" or a written option" if _is_derivative(c.symbol)
                        else "") + "."
                     + (" `--write-purchases` drafts the line from IB's "
                        "figure for you to review."
                        if c.broker_basis and not c.symbol.startswith(
                            FUTURES_PREFIXES) else ""))
        if year and r.pooled_with and not r.affects_year:
            d.append(f"{c.symbol} trades in {year} in "
                     f"{', '.join(r.pooled_with)}: one ACB pool across "
                     f"your taxable accounts (s.47), so this short "
                     f"changes that account's {year} gain.")
        if (year and r.affects_year and not r.in_year_dispositions
                and r.short_at_year_start):
            # A cover is no sale (InYrSales counts sales only): say why
            # the pair still bears on the year.
            d.append(f"short at the start of {year} and covered by a "
                     f"{year} purchase: the cover's gain or loss is in "
                     f"{year}.")
        _ikm = _in_kind_of(c)
        if _ikm is not None:
            d.append(_in_kind_line(_ikm))
        elif _late_of(c) is not None:
            d.append(_late_line(c, _late_of(c)))
        _sz = (sizes or {}).get((c.symbol, c.account))
        if _sz is not None:
            d.append(_opening_size_line(_sz))
        if year and r.short_at_year_start and not r.in_year_activity:
            d.append(f"still short at the start of {year}, with no {year} "
                     f"activity: no {year} gain depends on it; the "
                     f"purchase matters when the position next trades.")
        details.append(d if DETAILS else [])
    _table(hdr, body, details)


def _listed_pairs(mh_path):
    """The missing-history pairs `mh_path` lists — with the accounts'
    .tt OPENING cost=unknown lines when it is a project's own file
    (lib/missing_history.load_missing_history)."""
    from taxjson.lib.missing_history import load_missing_history
    return load_missing_history(Path(mh_path))


def _opening_sizes(txs, mh_path, year, types=None, country=None):
    """What `tjs run` opens for each .tt OPENING cost=unknown line —
    the same synthesize_openings call, sized from the rows through
    `year`'s end (or the project's): (symbol, account) -> its applied-
    log entry. {} when the file cannot be read."""
    from taxjson.lib.missing_history import (load_missing_history,
                                             sizing_until,
                                             synthesize_openings)
    try:
        pairs = load_missing_history(Path(mh_path))
        _o, log = synthesize_openings(txs, pairs, flag_stale=False,
                                      until=sizing_until(year),
                                      registered_accounts=types or None,
                                      country=country)
    except (OSError, ValueError):
        return {}
    return {(e['symbol'], e['account']): e for e in log}


def _opening_size_line(e) -> str:
    q = float(e.get('opening_qty') or 0.0)
    until = e.get('sized_through')
    if e.get('fixed'):
        how = (f"the {q:g} units its line states ({e.get('source')}, "
               f"dated {e.get('anchor_date')})")
    elif e.get('recorded_quantity') is not None:
        how = f"the `quantity` it records ({q:g} units)"
    elif until:
        how = f"{q:g} units, the deepest shortage of the rows through {until}"
    else:
        how = f"{q:g} units, the deepest shortage of every row"
    out = (f"the run opens {how}" if e.get('inserted')
           else f"the run opens nothing ({e.get('note') or 'not short'})")
    sa = e.get('short_again')
    if sa:
        out += (f"; it goes short again on {sa['date']} ({sa['qty']:g} "
                f"units) once that is used up")
    return out + "."


def _print_zero_section(title, rows, affects=False):
    if not rows:
        return
    _P.heading(title)
    for r in rows if affects else ():
        _found("affects", symbol=r.symbol, account=r.account, section="zero_cost", why=None)
    body, details = [], []
    for r in rows:
        why = "corp action" if r.looks_corp_action else "$0 cost"
        body.append([r.symbol, r.account, r.currency or '?',
                     f"{r.zero_cost_qty:.4f}", r.acquisition_date,
                     str(r.in_year_dispositions),
                     _money(r.in_year_proceeds), why])
        details.append([f"└ {r.description}"]
                       if r.description and DETAILS else [])
    _table(["Symbol", "Account", "Cur", "ZeroQty", "AcqDate", "InYrSales",
            "InYrProceeds", "Why"], body, details)


def _sheltered_title(yr, country) -> str:
    """Heading of the registered-account sections. It never starts with
    'AFFECTS', so the checklist does not count these rows as affecting
    the year's gain. The loss rule is named by the project's country."""
    rule = {"canada": "superficial-loss", "usa": "wash-sale"}.get(
        country or "", "cross-account loss")
    # A US project's sheltered accounts are IRAs / retirement accounts,
    # not Canada's registered accounts (A2-1319).
    kind = {"usa": "retirement-account (IRA)"}.get(country or "",
                                                   "registered-account")
    return (f"SHELTERED {yr} - {kind} positions: no reportable "
            f"gain there; the missing history matters only to the "
            f"{rule} walk:")


def _rename_sources(map_path, symbols):
    """{reported symbol: [ticker.map source spellings]} for each symbol
    (or option underlying) that a GLOBAL/TOBASE/JOURNAL rule renames
    INTO. {} without a readable map."""
    if not map_path or not symbols:
        return {}
    try:
        from taxjson.lib.map_file import load_map_file
        tm = load_map_file(Path(map_path))
    except Exception as e:                          # noqa: BLE001
        _diag(f"taxjson-missing-history: warning: could not read "
              f"{map_path} ({e}) — renamed symbols are not traced back.",
              file=sys.stderr)
        return {}
    from taxjson.lib.option_symbols import is_option_symbol, parse_option_underlying
    by_target = {}
    for attr in ("glob", "tobase", "journal"):
        for src, dst in (getattr(tm, attr, {}) or {}).items():
            by_target.setdefault(str(dst).upper(), set()).add(str(src))
    out = {}
    for sym in symbols:
        key = str(sym or "").upper()
        if is_option_symbol(key):
            key = str(parse_option_underlying(key) or key).upper()
        if key in by_target:
            out[sym] = sorted(by_target[key])
    return out


_WALK_THROUGH = ("Walk-through: docs/getting-started.md, step 5 "
                 "(https://github.com/taxjson/taxjson/blob/main/docs/"
                 "getting-started.md).")


def _print_zero_fix(country, cost) -> None:
    from taxjson.lib.country import is_canada
    _stk = ("a stock dividend: its declared amount as a .tt "
            "ADJUST line on the dividend date (or "
            "[[distributions]]); " if is_canada(country) else "")
    _P.gap()
    _P.line(f"To fix $0-cost shares, give them their {cost}:")
    for item in ((["a stock dividend: its declared amount as a .tt ADJUST "
                   "line on the dividend date (or [[distributions]])"]
                  if _stk else [])
                 + ["a merger or spin-off: its election (`tjs elections`)",
                    "shares transferred in: a .tt BUYSELL with the "
                    "original purchase date and cost"]):
        _P.para(f"- {item}", "  ", "    ")


def _project_root(path):
    """The project folder holding taxjson.toml beside a book file
    (<root>/work/<acct>_base.json) or one level up; None outside one."""
    try:
        p = Path(path).resolve()
    except (OSError, RuntimeError):
        return None
    for d in (p.parent, p.parent.parent):
        # (a multi-year project's year folder, whose taxjson.toml is
        # optional, is one: lib/project_layout)
        if _PL.has_config(d):
            return d
    return None


def _transfer_sidecar_rows(files):
    """Every TRANSFER row of the transfer sidecars beside the book files
    (work/<account>_<broker>_transfers.json — the rows `tjs run`
    leaves out of a taxable account's books), each stamped with its
    sidecar's account."""
    rows, seen = [], set()
    for f in files:
        d = Path(f).resolve().parent
        if d in seen:
            continue
        seen.add(d)
        for sc in sorted(d.glob("*_transfers.json")):
            try:
                doc = json.loads(sc.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            md = (doc.get("metadata") or {}) if isinstance(doc, dict) \
                else {}
            if not isinstance(md, dict) or md.get("kind") != \
                    "transfer_sidecar" or not md.get("account"):
                continue
            from taxjson.lib.dated_events import SIDECAR_BROKER
            if md.get("brokerage") == SIDECAR_BROKER:
                continue    # a .tt JOURNAL's legs: a move inside the account
            for t in doc.get("transactions") or []:
                if isinstance(t, dict) and t.get("action") == "TRANSFER":
                    rows.append(dict(t, account=md["account"]))
    return rows


def _write_purchases(args, txs, *, country, basis, types, journal,
                     unchecked):
    """--write-purchases: draft .tt purchase lines (tax-logic CA-ACB-15 /
    US-BASIS-08) into a file the run does not read."""
    from taxjson.lib.missing_history import format_purchase_drafts
    from taxjson.lib.purchase_drafts import draft_purchases
    from taxjson.lib.safe_write import backup_copy, write_atomic
    country = country or args.country
    if not country:
        _diag("taxjson-missing-history: error: --write-purchases needs the "
              "project's country: run it on a project's work/ files "
              "(`tjs find-missing-history --write-purchases`) or pass "
              "--country canada|usa.", file=sys.stderr)
        return 2
    mh_pairs = set()
    if args.missing_history:
        try:
            mh_pairs = set(_listed_pairs(args.missing_history))
        except (OSError, ValueError) as e:
            _diag(f"taxjson-missing-history: warning: could not read "
                  f"{args.missing_history}: {e}", file=sys.stderr)
    accounts = sorted({t.account for t in txs if t.account})
    if args.account:
        accounts = list(args.account)
    # Every account's transfer rows: the pairing reads them all, and
    # the drafts are for `accounts` only (backlog TJ-0599: --account
    # dropped the other accounts' transfer-ins before pairing).
    transfers = _transfer_sidecar_rows(args.files)
    renamed = _rename_sources(args.ticker_map,
                              {t.symbol for t in txs if t.symbol})
    # The transfer sidecars keep the broker's spelling; the books are
    # mapped by ticker.map (the merge stage's renames, to base) — the
    # map they were merged with: the run's effective map beside the
    # books (ticker.map plus the listings the run joined by their
    # transfer journal) when it wrote one, as the run's arrivals read
    # them (backlog TJ-0440).
    key = None
    from taxjson.lib.project_layout import EFFECTIVE_MAP as _EFF
    _eff = Path(args.files[0]).resolve().parent / _EFF
    _kmap = str(_eff) if _eff.is_file() else args.ticker_map
    if _kmap:
        try:
            from taxjson.lib.ticker_map_rules import map_symbol, merge_renames
            from taxjson.lib.map_file import load_map_file
            _ren = merge_renames(load_map_file(Path(_kmap)),
                                 to_base=True)

            def key(sym, _ren=_ren):
                return map_symbol(str(sym or "").strip().upper(), _ren)
        except (OSError, ValueError) as e:
            _diag(f"taxjson-missing-history: warning: could not read "
                  f"{_kmap} ({e}) — transfer-ins are matched "
                  f"to the books by their own spelling.", file=sys.stderr)
    # The transfer rows an in-kind move to or from a registered account
    # names (the last run's work/in_kind.json): never a slower move of
    # your own (backlog TJ-0074).
    # The moves' own legs: never a move of your own at all (backlog
    # TJ-0230).
    try:
        from taxjson.bin.taxjson_run import in_kind_taxable_legs
        _wd = Path(args.files[0]).resolve().parent
        in_kind = in_kind_taxable_legs(_wd, every=True)
        in_kind_moves = in_kind_taxable_legs(_wd, every=True,
                                             legs_only=True)
    except Exception:                                   # noqa: BLE001
        in_kind, in_kind_moves = set(), set()
    # The project's .tt NOTOWN lines: a transfer-in whose pairing one
    # undoes came from outside the books (backlog TJ-0075).
    not_own = []
    # The run's own pairing of the transfer rows (pipeline/stages.
    # own_move_plan: the rows of the taxable share accounts, crypto and
    # `transfers = true` accounts left out, the in-kind moves' legs as
    # the run reads them), not a copy of it on other rows (backlog
    # TJ-0599). Without a project around the books, the drafts pair the
    # sidecars' rows themselves.
    own_moves = None
    _root = _project_root(args.files[0])
    if _root is not None:
        _accts = (_PL.read_config_soft(_root) or {}).get("accounts") or {}
        try:
            from taxjson.bin.taxjson_run import own_move_plan
            own_moves = own_move_plan(
                _root, Path(args.files[0]).resolve().parent,
                not_own=not_own)
        except Exception as e:                          # noqa: BLE001
            _diag(f"taxjson-missing-history: warning: the run's pairing "
                  f"of your transfer rows could not be read "
                  f"({type(e).__name__}: {e}) — the drafts pair them "
                  f"themselves.", file=sys.stderr)
            own_moves = None
            try:
                from taxjson.lib.transfer_in import read_not_own
                not_own = read_not_own(_root, list(_accts))
            except Exception:                           # noqa: BLE001
                not_own = []
        # A transfer-in of a crypto or `transfers = true` account is no
        # arrival the run books (its pairing leaves them out): not
        # drafted.
        _tables = typed_accounts(_accts)
        transfers = [r for r in transfers
                     if not ((_a := account_of(_tables, str(r.get("account")))).crypto
                             or _a.transfers)]
    drafts, gaps = draft_purchases(
        txs, accounts=set(accounts), country=country, symbol_key=key,
        year=None if args.all_history else args.year, date_basis=basis,
        transfer_rows=transfers, registered_accounts=types or None,
        journal_symbols=journal, listed_pairs=mh_pairs,
        rename_sources=renamed, in_kind_legs=in_kind, not_own=not_own,
        in_kind_moves=in_kind_moves, own_moves=own_moves)
    by_acct = {}
    for d in drafts:
        by_acct.setdefault(d.account, [[], []])[0].append(d)
    for g in gaps:
        by_acct.setdefault(g.account, [[], []])[1].append(g)
    scope = (f" with a sale in {args.year}" if args.year
             and not args.all_history else "")
    if not drafts:
        _P.para(f"No purchase to draft{scope}: no sale with no purchase in "
                f"your files carries a broker cost (IB's Basis), and no "
                f"transfer-in that needs a purchase line states a book "
                f"value." + (f" Not drafted: {len(gaps)}." if gaps else ""))
        for g in gaps:
            _P.para(f"- not drafted: {g.symbol} [{g.account}] {g.date} "
                    f"{g.quantity:g} units — {g.reason}", "  ", "    ")
        return 1 if unchecked else 0
    explicit = Path(args.write_purchases) if args.write_purchases else None
    drafting = sorted(a for a, (ds, _) in by_acct.items() if ds)
    if explicit is not None and len(drafting) > 1:
        _diag(f"taxjson-missing-history: error: drafts for "
              f"{len(drafting)} accounts ({', '.join(drafting)}) — a .tt "
              f"file belongs to one account: name it (--account, or "
              f"`tjs find-missing-history ACCOUNT --write-purchases "
              f"FILE`), or leave FILE out to write "
              f"inputs/<account>/{DRAFT_NAME} for each.", file=sys.stderr)
        return 2
    root = _project_root(args.files[0])
    if explicit is None and root is None:
        _diag(f"taxjson-missing-history: error: no project around "
              f"{args.files[0]} — pass --write-purchases FILE.",
              file=sys.stderr)
        return 2
    if explicit is None:
        # The account name becomes a folder name: one read from the
        # books ("../x") would write outside the project, so it must be
        # a valid name AND one of the project's accounts (security
        # review L5).
        from taxjson.lib.config_check import ACCOUNT_NAME_RE
        from taxjson.lib.missing_history import _project_doc_near
        configured = _project_doc_near(args.files[0]).get("accounts") or {}
        for a in drafting:
            if not ACCOUNT_NAME_RE.fullmatch(a) or a not in configured:
                _diag(f"taxjson-missing-history: error: the books name "
                      f"account {ascii(a)}, which is not an account in "
                      f"taxjson.toml (have: "
                      f"{', '.join(sorted(configured)) or '-'}) — not "
                      f"written; rebuild the books with `tjs run`, "
                      f"or pass --write-purchases FILE.", file=sys.stderr)
                return 2
    targets = {a: (explicit if explicit is not None
                   else _PL.inputs_dir(root) / a / DRAFT_NAME)
               for a in drafting}
    for a, out in targets.items():
        if (out.exists() or out.is_symlink()) and not args.force:
            _diag(f"taxjson-missing-history: error: {out} already exists "
                  f"— not overwritten (it may hold your edits). Rename "
                  f"what you reviewed to .tt first, or pass --force to "
                  f"replace it (the old file is kept as "
                  f"{out.name}.bak, or the next free .bakN).",
                  file=sys.stderr)
            return 1
        if out.suffix.lower() in (".tt", ".csv"):
            _diag(f"taxjson-missing-history: error: {out.name}: a draft "
                  f"must not end in {out.suffix} — the run would read it "
                  f"before you reviewed it (use a name ending in .txt, "
                  f"e.g. {DRAFT_NAME}).", file=sys.stderr)
            return 2
    for a in drafting:
        ds, gs = by_acct[a]
        out = targets[a]
        text = format_purchase_drafts(ds, gs, country=country, account=a,
                                      date_basis=basis)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.is_file() and not out.is_symlink():
                # The next free .bak/.bakN: an earlier backup is never
                # overwritten, a link at the name never written through
                # (security review M1/L5).
                bak = backup_copy(out)
                _out.put(f"  kept the previous {out.name} as "
                         f"{bak.name}", file=sys.stderr)
            write_atomic(out, text)
        except OSError as e:
            _diag(f"taxjson-missing-history: error: cannot write {out}: "
                  f"{e}", file=sys.stderr)
            return 2
        n_lot = sum(1 for d in ds if d.source == "ib-lot")
        n_ib = sum(1 for d in ds if d.source == "ib-basis")
        n_tr = sum(1 for d in ds if d.source == "transfer")
        n_date = sum(1 for d in ds if d.date is None)
        n_cost = sum(1 for d in ds if d.cost is None)
        n_chk = sum(1 for d in ds if d.warn)
        shown = _PL.shown(out, root) if root else out
        parts = [f"{n} {what}" for n, what in (
            (n_lot, "from IB's closed lots"),
            (n_ib, "from IB's Basis"),
            (n_tr, "from a transfer-in's book value")) if n]
        _P.para(f"Wrote {len(ds)} draft purchase line(s) for {a} to {shown} "
                f"({'; '.join(parts)}).")
        todo = [f"{n} need {what}" for n, what in (
            (n_date, f"the purchase date ({_PH_DATE})"),
            (n_cost, f"the cost ({_PH_COST})"),
            (n_chk, "a CHECK resolved")) if n]
        if todo:
            _P.para(f"{'; '.join(todo)}.", "  ", "  ")
        if gs:
            _P.para(f"{len(gs)} sale(s) or transfer-in(s) of {a} could "
                    f"not be drafted — listed at the end of the file.",
                    "  ", "  ")
    _P.gap()
    _P.para("taxjson does not read a draft. Review every line, fill in "
            "the placeholders, then rename the file to end in .tt (e.g. "
            "purchases.tt) and `tjs run`; `tjs find-missing-"
            "history` should then drop the fixed positions.")
    if root:
        _say_shared_drafts(root, targets.values())
    return 1 if unchecked else 0


def _say_shared_drafts(root, paths) -> None:
    """For each draft in the exports every year's project reads, the one
    note of a file written there, the filed years it does not reach named
    (lib/project_layout `shared_write_note`; TJ-5914)."""
    from taxjson.lib.out import emit
    for out in paths:
        note = _PL.shared_write_note(root, out, draft=True)
        if note is not None:
            emit("note", note[0], prog="taxjson-missing-history", details=note[1])


def _mh_args(argv):
    """The command line (`--help` prints the module's docstring), read
    from `argv` (main)."""
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", metavar="FILE",
                    help="per-account base JSON (full history), e.g. "
                         "work/<account>_base.json")
    ap.add_argument("--year", type=tax_year, metavar="YYYY",
                    help="tax year to assess relevance against; omit to list "
                         "every short position with no year scope")
    ap.add_argument("--account", metavar="NAME", action="append",
                    default=None,
                    help="only report this account (repeatable: these "
                         "accounts)")
    ap.add_argument("--unchecked-account", action="append", default=[],
                    metavar="NAME",
                    help="an account the caller could not supply a book "
                         "for (repeatable): reported as NOT checked, so "
                         "the run never ends in an all-clear")
    ap.add_argument("--missing-history", metavar="DIR",
                    help="the project folder: the pairs its accounts' .tt "
                         "OPENING cost=unknown lines cover (the run "
                         "applies them) are listed apart, not as work "
                         "still to do")
    # The flag's old name (the file was phantoms.json): hidden.
    ap.add_argument("--phantoms", metavar="FILE", dest="phantoms_old",
                    help=argparse.SUPPRESS)
    ap.add_argument("--include-options", action="store_true",
                    help="also include OCC option symbols and futures (a "
                         "negative position is normal sell-to-open, so "
                         "skipped by default — except a sale the broker "
                         "codes CLOSING, IB code C, which is always "
                         "reported)")
    ap.add_argument("--ticker-map", metavar="FILE",
                    help="the project's ticker.map: a reported symbol "
                         "that is a rename target is shown with the "
                         "broker's own ticker, where a missing buy "
                         "belongs")
    ap.add_argument("--write-purchases", metavar="FILE", nargs="?",
                    const="", default=None,
                    help="instead of the report, DRAFT .tt purchase lines "
                         "from the broker's own cost evidence (IB's Basis "
                         "on a closing sale with no purchase in the files, "
                         "a transfer-in's stated book value) into a "
                         "file the run does not read: default "
                         f"inputs/<account>/{DRAFT_NAME} in the project. "
                         "Review it, fill in the placeholders, and rename "
                         "it to .tt")
    ap.add_argument("--all-history", action="store_true",
                    help="with --write-purchases: draft every position, "
                         "not only those with a sale in --year")
    ap.add_argument("--force", action="store_true",
                    help="with --write-purchases: replace an existing "
                         "draft (kept as <file>.bak, or the next free "
                         "<file>.bakN)")
    ap.add_argument("--details", action="store_true",
                    help="also print each row's reasoning, the fix steps "
                         "and the walk-through (docs/output-style.md)")
    ap.add_argument("--json", action="store_true",
                    help="print the findings as one JSON document, each "
                         "work-to-do row by its section (docs/settings.md, "
                         "`tjs find-missing-history --json`), not the report")
    ap.add_argument("--late-rename", nargs=4, action="append", default=[],
                    metavar=("ACCOUNT", "SYMBOL", "DATE", "NEW"),
                    help="a trade in SYMBOL after its rename to NEW on "
                         "DATE that no declaration resolves (repeatable): "
                         "the short it makes is said so, its fix the "
                         ".tt RENAME line, not a purchase")
    ap.add_argument("--in-kind", metavar="FILE",
                    help="the run's work/in_kind.json: a short an in-kind "
                         "withdrawal NOT booked explains is said so, its "
                         "fix the move's INKIND line, not a purchase")
    ap.add_argument("--country", choices=("canada", "usa"),
                    help="with --write-purchases outside a project: the "
                         "country whose rules the draft's notes follow, "
                         "and whose default tax_date dates its lines and "
                         "its --year (a project's taxjson.toml decides "
                         "otherwise)")
    args = ap.parse_args(argv)
    if args.json and args.write_purchases is not None:
        ap.error("--json reports; --write-purchases writes drafts: give one")
    if args.json and not args.year:
        ap.error("--json lists what affects one tax year: give --year YYYY")
    return args


def _mh_unchecked(failed, args):
    """What the report says it did not check: each input it could not
    read and each --unchecked-account (main)."""
    # Anything not read is anything not checked: an all-clear (exit 0)
    # after a load error read as "nothing affects the year" in the
    # checklist (2026-09 audit R1-336, S047-18).
    unchecked = ([Path(f).name for f in failed]
                 + [f"account {a} (no book)"
                    for a in args.unchecked_account])
    return unchecked


def _mh_links(txs, args):
    """The mergers split across two symbols, reconstructed (the
    account's only with --account), and their old and new
    (symbol, account) pairs (main)."""
    # --- 0. Reconstruct split-across-symbols mergers first, so the two halves
    #        (old removed / new received) are reported as one event rather than
    #        an unrelated short + $0-basis buy. ---
    links = detect_corp_action_links(txs, include_options=args.include_options)
    if args.account:
        links = [l for l in links if l.account in args.account]
    linked_old = {(l.old_symbol, l.account) for l in links}
    linked_new = {(l.new_symbol, l.account) for l in links}
    return links, linked_old, linked_new


def _mh_country(args, basis):
    """The project's country (None outside a project), its cost word,
    and the date basis: outside a project, the drafts' --country's
    default tax_date (else settle), said in a note (main)."""
    # The project's country names the registered-account rule in the
    # SHELTERED sections (superficial loss vs wash sale); None outside a
    # project (tax_date_near above already refused a bad country).
    from taxjson.lib.missing_history import _project_doc_near
    from taxjson.lib.country import settings_country
    country = (settings_country(_project_doc_near(args.files[0])
                                .get('settings') or {})
               if basis is not None else None)
    # The cost word in the hints: each country's own (A2-1319).
    from taxjson.lib.country import COST_TERM
    _cost = COST_TERM[country]
    if basis is None:
        # No project: the drafts' --country sets the basis, as a
        # project's country would — a US lot keeps IB's trade date, the
        # start of its holding period, and the year scope is the trade
        # date's (backlog TJ-0711); the report's, settle.
        from taxjson.lib.country import default_tax_date
        drafts_for = (args.country if args.write_purchases is not None
                      else None)
        basis = default_tax_date(drafts_for) if drafts_for else "settle"
        _diag("taxjson-missing-history: note: no taxjson.toml beside the "
              "input — a row's tax year is taken from its "
              f"{'TRADE' if basis == 'trade' else 'SETTLEMENT'} date"
              + (f", the default tax_date of --country {drafts_for}"
                 if drafts_for else "")
              + " (run it on a project's work/ files to use the project's "
              "country and tax_date)", file=sys.stderr)
    return country, _cost, basis


def _mh_journal(args, txs):
    """The journal days: ticker.map's JOURNAL lines (a warning when it
    cannot be read), the journals of the parsed exports beside the
    books, or else a JOURNAL line's days read from the books (main)."""
    # Journal days: a same-day Norbert's-gambit pair is not a one-day
    # short with a missing purchase (audit A2-0636 / A2-0309) — on the
    # days that hold a journal only: a join of the run, a broker journal
    # the project's parsed exports show (the work/ folder beside the
    # books), a legacy ticker.map JOURNAL line's days of opposite trades
    # (lib/missing_history.walk_journal_symbols).
    from taxjson.lib.missing_history import JournalDays
    journal = JournalDays()
    if args.ticker_map:
        from taxjson.lib.missing_history import journal_targets
        try:
            journal = journal_targets(args.ticker_map)
        except Exception as e:                      # noqa: BLE001
            _diag(f"taxjson-missing-history: warning: could not read "
                  f"{args.ticker_map} ({e}) — its JOURNAL lines are not "
                  f"read.", file=sys.stderr)
    from taxjson.lib.missing_history import walk_journal_symbols
    _lines = set(journal)
    for _wd in sorted({Path(f).resolve().parent for f in args.files}):
        journal |= walk_journal_symbols(_wd, args.ticker_map)
    if _lines and not journal.inputs_read:
        # Books with no parsed exports beside them: a JOURNAL line's
        # days are read from the books (books_journal_days).
        from taxjson.lib.missing_history import books_journal_days
        journal |= books_journal_days(txs, _lines)
    return journal


def _mh_drop_covers(args, txs, types, country=None):
    """The books without the covers of the shorts a .tt line declares
    (--missing-history); the books as given without it (main)."""
    # A short a .tt line declares (TJ-0844): its cover leaves the walks.
    if args.missing_history:
        from taxjson.lib.missing_history import (drop_answered_covers,
                                                 short_opening_rows)
        txs = drop_answered_covers(txs, short_opening_rows(
            _opening_sizes(txs, args.missing_history, args.year,
                           types or None, country).values()), country)
    return txs


def _accounts_shown(args: argparse.Namespace, lead: str = "") -> str:
    """`account margin` / `accounts margin, ib` of --account, after
    `lead` ("" when none was given)."""
    names = list(args.account or [])
    if not names:
        return ""
    return (lead + ("account " if len(names) == 1 else "accounts ")
            + ", ".join(names))


def _mh_candidates(txs, args, types, journal, country=None):
    """The positions that go short (the account's only with --account),
    split into the broker-marked real shorts and the rest (main), a
    day's rows walked as the country's engine books them (TJ-5264)."""
    candidates = detect_missing_history(txs, include_options=args.include_options,
                                 include_broker_shorts=True,
                                 registered_accounts=types or None,
                                 journal_symbols=journal, country=country)
    if args.account:
        candidates = [c for c in candidates if c.account in args.account]
    # A short the broker itself marks as a short sale (RBC "SHORT." /
    # "COVER SHORT.") is a real short, not a missing buy: reported apart
    # and never offered as missing history (audit R1-8 — a real loss
    # vanished behind one).
    broker_shorts = [c for c in candidates if c.broker_marked_short]
    candidates = [c for c in candidates if not c.broker_marked_short]
    return broker_shorts, candidates


def _mh_short_rows(year_pool, txs, candidates, args, country, types, basis, journal,
                   linked_old):
    """Each short's year relevance, its ACB pool's other accounts read
    (year_pool), but the old symbol of a reconstructed merger (main)."""
    _pool = year_pool(txs, candidates, args.year, country=country,
                      registered=types, date_basis=basis)
    short_rows = [r for r in assess_tax_year_relevance(txs, candidates, args.year,
                                                       date_basis=basis,
                                                       journal_symbols=journal,
                                                       pool=_pool,
                                                       registered_accounts=types or None,
                                                       country=country)
                  if (r.candidate.symbol, r.candidate.account) not in linked_old]
    return short_rows


def _mh_covers_stale(txs, args, basis, journal, types, mh_name, country=None):
    """The broker-marked covers no short in the data backs, and the
    OPENING cost=unknown entries today's detection would not propose:
    the stale ones (each named by its place), those whose purchase is in
    the books now, and the stale pairs' files (main)."""
    # --- 1b. Broker-marked covers no short in the data backs (RBC
    #         "COVER SHORT.", IB code C on a buy): the short was opened
    #         before the data — the mirror of a sale going short (audit
    #         A2-0306, IB twin A2-0175). ---
    covers = [c for c in detect_unbacked_covers(
                  txs, include_options=args.include_options,
                  date_basis=basis, journal_symbols=journal,
                  registered_accounts=types or None, country=country)
              if not args.account or c.account in args.account]

    # --- 1c. missing-history entries today's detection would NOT propose
    #         (a broker-marked real short, a written option): applied by
    #         the run anyway, so listed for removal (A2-0639 / A2-0311). ---
    stale = []
    ph_pairs = set()
    if args.missing_history:
        _fixed = {}
        try:
            _l = _listed_pairs(args.missing_history)
            ph_pairs = set(_l)
            _fixed = getattr(_l, "fixed", {}) or {}
        except (OSError, ValueError):
            pass                     # reported below (the _ph read)
        stale = [e for e in stale_missing_history_entries(
                     txs, ph_pairs, file_name=mh_name, complete=True,
                     country=country)
                 if not args.account or e.account in args.account]
        for e in stale:
            # (a .tt OPENING cost=unknown line is named by its place)
            _fx = _fixed.get((e.symbol.upper(), e.account))
            if _fx is not None:
                e.file_name = _fx.where
                if e.reason == 'complete':
                    e.opens = float(_fx.quantity)
        # (A short line is answered by its cover: never stale.)
        stale = [e for e in stale if float(getattr(_fixed.get(
            (e.symbol.upper(), e.account)), 'quantity', 1.0)) > 0]
    # Entries whose purchase is in the books now: the run still opens a
    # .tt line's units (never sized, CA-ACB-11), so they are work to do
    # too — listed apart from the REMOVE ones; the checklist counts both
    # (audit 2026-10-23 #1).
    complete = [e for e in stale if e.reason == 'complete']
    stale = [e for e in stale if e.reason != 'complete']
    complete = _mh_replaced(txs, args, mh_name) + [
        e for e in complete if not _replaced_line(e, txs, args)]
    stale_pairs = {(e.symbol.upper(), e.account): e.file_name
                   for e in stale}
    return covers, stale, complete, stale_pairs


def _replaced_log(txs, args):
    """{line's file:line: its applied-log entry} of the OPENING
    cost=unknown lines an opening snapshot replaces in these books
    (lib/missing_history.synthesize_openings: the run's own verdict;
    backlog TJ-5007). {} when the lines cannot be read or applied (said
    by the read of the lines)."""
    if not args.missing_history:
        return {}
    from taxjson.lib.missing_history import synthesize_openings
    try:
        _o, log = synthesize_openings(txs, _listed_pairs(args.missing_history),
                                      flag_stale=False)
    except (OSError, ValueError):
        return {}
    return {str(e.get('source')): e for e in log
            if e.get('replaced_by_snapshot')
            and (not args.account or e.get('account') in args.account)}


def _replaced_line(e, txs, args) -> bool:
    """Is the stale entry `e` a line an opening snapshot replaces?"""
    return str(e.file_name) in _replaced_log(txs, args)


def _mh_replaced(txs, args, mh_name):
    """The OPENING cost=unknown lines an opening snapshot replaces, as
    entries of reason 'replaced' (`marker`: the snapshot, "SYMBOL
    dated DATE"): the run opens none of them, and their sales are in the
    totals at the snapshot's cost."""
    from taxjson.lib.missing_history import StaleMissingHistoryEntry
    out = []
    for where, e in sorted(_replaced_log(txs, args).items()):
        snap = e['replaced_by_snapshot']
        out.append(StaleMissingHistoryEntry(
            e.get('declared_symbol') or e['symbol'], e['account'], 'replaced',
            marker=f"{snap['symbol']} dated {snap['date']}",
            file_name=where or mh_name))
    return out


def _mh_zero(args, txs, basis, country, linked_new, types):
    """The $0-cost acquisitions: the ones an election declares at $0,
    those later sold, and those still held in a taxable account (main)."""
    # --- 2. $0-cost corp-action acquisitions later sold (and, apart,
    #        those still held: their cost is understated now) ---
    from taxjson.lib.country import stock_dividend_zero_cost
    # A spin-off whose election declares the $0 value (fmv_per_share=0
    # written by the user) is answered: listed apart, never as missing
    # cost (corp_actions.declares_zero_value).
    from taxjson.lib.corp_actions import declared_zero_value_events
    _root = _project_root(args.files[0])
    zero_all = [r for r in detect_zero_basis_acquisitions(
                    # (a marked CLOSE's unbacked units are no $0 purchase: TJ-5378)
                    without_no_shares(read_marked_closes(txs, country),
                                      _root / "work" if _root is not None else None),
                    args.year, include_options=args.include_options,
                    date_basis=basis, include_held=True,
                    stock_dividends_spread=(
                        country is not None
                        and not stock_dividend_zero_cost(country)),
                    declared_events=(declared_zero_value_events(_root)
                                     if _root is not None else ()),
                    country=country)
                if (r.symbol, r.account) not in linked_new
                and (not args.account or r.account in args.account)]
    zero_declared = [r for r in zero_all if r.declared
                     and (r.still_held_qty > 0
                          or (r.sold and r.affects_year))
                     and not is_registered_account(r.account, types or None,
                                                   country)]
    zero_all = [r for r in zero_all if not r.declared]
    zero_rows = [r for r in zero_all if r.sold]
    zero_held = [r for r in zero_all if r.still_held_qty > 0
                 and not is_registered_account(r.account, types or None,
                                               country)]
    return zero_declared, zero_rows, zero_held


def _mh_print_covers(args, covers, country=None):
    """The broker-marked covers no short in the data backs, by their
    relevance to the tax year, with what to add (_mh_print_found)."""
    from taxjson.lib.country import is_canada
    # A Canadian run applies the reading itself (CA-ACB-11, CA-OPT-12;
    # backlog TJ-5349): each cover is reported by hand and adds no
    # long. The US engine still carries the buy as a new long.
    by_hand = country is not None and is_canada(country)
    _P.heading("COVERS OF A SHORT OPENED BEFORE THE DATA — missing history"
               + (", as the run applies it" if by_hand else "")
               + f": {len(covers)}")
    yr_c = str(args.year) if args.year else None
    aff = [c for c in covers if yr_c is None or c.date.startswith(yr_c)]
    # (TJ-0844: the long an earlier cover left is in this year's costs.)
    old = [c for c in covers if yr_c is not None and c.date[:4] < yr_c]
    oth = [c for c in covers if c not in aff and c not in old]
    # What to add: the short sale itself; --write-missing-history
    # drafts a line for a share short only, so an option's row names
    # its own line (it said --write-missing-history, which drafts
    # nothing for one).
    # (No line for a cover the account's own short backs in part: TJ-5379.)
    _whole = [c for c in covers if c.backed <= 1e-9]
    _opts = any(_is_derivative(c.symbol) for c in _whole)
    _shares = any(not _is_derivative(c.symbol) for c in _whole)
    _add = " or ".join(
        (["--write-missing-history"] if _shares else [])
        + (["for a contract `OPENING <date> <SYMBOL> -<qty> cost=unknown`"
            if _shares else
            "`OPENING <date> <SYMBOL> -<qty> cost=unknown`"]
           if _opts else []))
    for title, rows, section in (
            ((f"AFFECTS {yr_c} - covering the short is the disposition; "
              f"its gain or loss is missing ("
              + ("the run reports the buy by hand, out of the totals, "
                 "and adds no long" if by_hand else
                 "the books carry the buy as a new long")
              + "). Add the short sale (or the write) that opened it "
              "(date, proceeds) to a .tt file in this account"
              + (f", or a line with its proceeds unknown ({_add}):" if _add else ":")
              if DETAILS else
              f"AFFECTS {yr_c} - a cover's gain is missing"
              + (" (reported by hand)" if by_hand else "")
              + "; add its short sale as a .tt line"
              + (f", or {_add}:" if _add else ":"))
             if yr_c else
             "Broker-marked covers with no short in the data:", aff,
             "cover" if yr_c else None),
            ((f"NOT relevant to {yr_c} - an earlier year's cover, "
              f"reported by hand in its own year:" if by_hand else
              f"AFFECTS {yr_c} - an earlier year's cover: the books still "
              f"carry it as a long, in this year's costs:"), old,
             None if by_hand else "earlier_cover"),
            (f"NOT relevant to {yr_c} - later covers:", oth, None)):
        if not rows:
            continue
        _P.heading(title)
        for c in rows if section else ():
            _found("affects", symbol=c.symbol, account=c.account, section=section, why=None)
        _table(["Symbol", "Account", "Date", "Unbacked", "Cost",
                "Marker"],
               [[c.symbol, c.account, c.date, f"{c.unbacked_qty:.4f}",
                 _money(c.proceeds), c.marker] for c in rows])


def _mh_print_found(args, broker_shorts, stale_pairs, mh_name, stale, complete, covers,
                    zero_held, _cost, zero_declared, country=None):
    """The report's heading and the findings that need no purchase: the
    broker-marked shorts, the stale and complete entries, the unbacked
    covers and the $0-cost shares held or declared (main)."""
    _P.line(f"MISSING COST BASIS — "
            + (f"tax year {args.year}" if args.year else "all history")
            + _accounts_shown(args, ", "))
    _P.gap()

    if broker_shorts:
        _P.heading(f"BROKER-MARKED SHORT SALES — real shorts, not missing "
                   f"history: {len(broker_shorts)}")
        for c in broker_shorts:
            _how = ("codes the sale O (opening)"
                    if c.short_marker == 'IB code O'
                    else "marks the sales SHORT." if c.short_marker
                    in ('', 'SHORT.')
                    else f"marks the sales short ({c.short_marker})")
            _listed = stale_pairs.get((str(c.symbol).upper(), c.account))
            _P.para(f"- {c.symbol} [{c.account}] went short on "
                    f"{c.first_negative_date} (peak {c.peak_short:g}); the "
                    f"broker {_how}"
                    + (f" — but {_listed} LISTS it: remove that entry."
                       if _listed else ""), "", "  ")
        _P.line(f"Nothing to fix for a real short: do not add it to "
                f"{mh_name}.")

    if stale:
        # Heading starts with REMOVE: the checklist counts these rows.
        # Each row names the line's own file and line: a hand-written
        # .tt OPENING line is not in missing_history.tt (backlog
        # TJ-0165, TJ-0401).
        _P.heading(f"NOT MISSING HISTORY — OPENING cost=unknown entries "
                   f"the run applies to a real short or a written option: "
                   f"{len(stale)}")
        _P.line(f"REMOVE from {_entries_file(stale, mh_name)} - the run "
                f"applies them and they move a real gain or loss off the "
                f"totals:")
        for e in stale:
            _P.line(_entry_row(e, mh_name))
            _found("remove", **_entry_found(e, mh_name))
            if DETAILS:
                _P.para(stale_entry_message(e), "    ", "    ")

    replaced = [e for e in complete if e.reason == 'replaced']
    complete = [e for e in complete if e.reason != 'replaced']
    if replaced:
        # The REPLACED line heads the rows the checklist counts.
        _P.heading(f"REPLACED BY AN OPENING SNAPSHOT — OPENING cost=unknown "
                   f"entries that open nothing: {len(replaced)}")
        _P.line(f"REPLACED in {_entries_file(replaced, mh_name)} - an "
                f"opening snapshot dated on or after the line replaces it: "
                f"the run opens nothing for it and its sales are in the "
                f"totals at the snapshot's cost; delete it:")
        for e in replaced:
            _P.line(_entry_row(e, mh_name))
            _found("replaced", **_entry_found(e, mh_name))
            if DETAILS:
                _P.para(f"{e.file_name}: the opening snapshot of {e.marker} "
                        f"replaces this line as it replaces the earlier "
                        f"rows (the snapshot is the position on its day). "
                        f"Delete the line (keep it, dated after the "
                        f"snapshot, only for units that came after it).",
                        "    ", "    ")
    if complete:
        # The STALE line heads the rows the checklist counts.
        _P.heading(f"PURCHASE NOW IN THE BOOKS — OPENING cost=unknown "
                   f"entries the run still applies: {len(complete)}")
        _P.line(f"STALE in {_entries_file(complete, mh_name)} - the "
                f"position never goes short without it, yet the run still "
                f"opens its units at an unknown cost (their sales stay out "
                f"of the totals); delete it:")
        for e in complete:
            _P.line(_entry_row(e, mh_name))
            _found("stale", **_entry_found(e, mh_name))
            if DETAILS:
                _P.para(stale_entry_message(e), "    ", "    ")

    if covers:
        _mh_print_covers(args, covers, country)

    if zero_held:
        _P.heading(f"$0-COST SHARES STILL HELD — their sale will overstate "
                   f"the gain: {len(zero_held)} pair(s)")
        _P.line(f"HELD - no gain yet; give them their {_cost} before they "
                f"are sold:")
        body, details = [], []
        for r in zero_held:
            _found("held", symbol=r.symbol, account=r.account)
            why = "corp action" if r.looks_corp_action else "$0 cost"
            body.append([r.symbol, r.account, r.currency or '?',
                         f"{r.still_held_qty:.4f}", f"{r.zero_cost_qty:.4f}",
                         r.acquisition_date, why])
            details.append([f"└ {r.description}"] if r.description else [])
        _table(["Symbol", "Account", "Cur", "HeldQty", "ZeroQty", "AcqDate",
                "Why"], body, details)

    if zero_declared:
        # Never an AFFECTS / REMOVE heading: the checklist counts none
        # of these rows.
        _P.heading(f"DECLARED $0 COST — answered by your election: "
                   f"{len(zero_declared)} pair(s)")
        _P.line("INFO - a spin-off booked at the $0 value its election "
                "declares (fmv_per_share=0); nothing to do:")
        _table(["Symbol", "Account", "HeldQty", "ZeroQty", "AcqDate",
                "Event"],
               [[r.symbol, r.account, f"{r.still_held_qty:.4f}",
                 f"{r.zero_cost_qty:.4f}", r.acquisition_date,
                 ", ".join(r.event_ids) or "?"] for r in zero_declared],
               [[] for _ in zero_declared])
        _one = zero_declared[0]
        _P.para("To change it: `tjs elections "
                + (f"{_one.account} --redo --event {_one.event_ids[0]}`"
                   if len(zero_declared) == 1 and len(_one.event_ids) == 1
                   else "ACCOUNT --redo --event ID`")
                + ".")


def _mh_covered_by(args, yr, short_rows, txs, types, journal, basis, year_pool, country):
    """The pairs the missing-history file lists, and, for a tax year,
    the openings the run booked for them and the pairs those leave
    short, walked with the books (main)."""
    # Pairs the missing-history file already covers (R1-339: the report
    # kept asking for the file-writing step the user had done, and the
    # checklist step never cleared).
    _ph: set = set()
    if args.missing_history:
        try:
            _ph = {(str(s_).upper(), str(a_).lower())
                   for s_, a_ in _listed_pairs(args.missing_history)}
        except (OSError, ValueError) as e:
            _diag(f"taxjson-missing-history: warning: could not read "
                  f"{args.missing_history}: {e}", file=sys.stderr)
    # A line an opening snapshot replaces opens nothing: it covers no
    # pair (listed under REPLACED; backlog TJ-5007).
    _ph -= {(str(e['symbol']).upper(), str(e['account']).lower())
            for e in _replaced_log(txs, args).values()}

    # The openings the run booked, walked with the books as the closing
    # summary walks them (first_run.uncovered_short_sales): a used-up
    # opening leaves its later sale unresolved (backlog TJ-0958, TJ-1170),
    # and the lines on the old symbols of a rename cover the new one
    # (TJ-0959, TJ-1199). None: no booked opening to read, a pair is
    # covered by its name alone.
    _walked = None
    _logged = {}
    if yr and _ph and short_rows:
        from taxjson.lib.first_run import logged_openings
        _logged = {k: v for k, v in logged_openings(
                       Path(args.files[0]).resolve().parent).items()
                   if k in _ph}
        if _logged:
            _with = txs + [t for rows_ in _logged.values() for t in rows_]
            _after = [c for c in detect_missing_history(
                          _with, include_options=args.include_options,
                          include_broker_shorts=True,
                          registered_accounts=types or None,
                          journal_symbols=journal, country=country)
                      if not c.broker_marked_short]
            _walked = {
                (str(r.candidate.symbol).upper(),
                 str(r.candidate.account).lower())
                for r in assess_tax_year_relevance(
                    _with, _after, yr, date_basis=basis,
                    journal_symbols=journal,
                    pool=year_pool(_with, _after, yr, country=country,
                                   registered=types, date_basis=basis),
                    registered_accounts=types or None, country=country)
                if r.affects_year or r.pooled_with}
    return _ph, _walked, _logged


def _mh_links_section(links, _cost):
    """Section 0, the reconstructed mergers (main)."""
    # === Section 0: reconstructed mergers ===
    if links:
        _P.heading(f"RECONSTRUCTED MERGERS — old symbol to new symbol: "
                   f"{len(links)} event(s)")
        for l in links:
            ratio = f", ratio {l.ratio:g} new=1 old" if l.ratio else ""
            _P.para(f"- {l.date} [{l.account}]  {l.old_symbol} "
                    f"({l.old_company or '?'}) to {l.new_symbol} "
                    f"({l.new_company or '?'}){ratio}", "", "  ")
            if DETAILS:
                _P.para(f"{l.old_qty:g} {l.old_symbol} removed; "
                        f"{l.new_qty:g} {l.new_symbol} received at $0 "
                        f"basis. The old shares' {_cost} is missing (their "
                        f"purchase isn't in your data). Supply it so "
                        f"{l.new_symbol} carries the correct basis - "
                        f"otherwise {l.new_symbol}'s sale gain is "
                        f"overstated by that amount.", "  ", "  ")
        if not DETAILS:
            _P.line(_act(f"Supply the old shares' {_cost}: the new shares "
                         f"carry it at $0 now",
                         "tjs find-missing-history --details"))


def _mh_truncated(txs, args, yr, types, short_rows, _walked, _covered, mh_name, country):
    """Section 1, the truncated history: the opening the run applies for
    each listed pair, and the shorts by their relevance to the tax year
    (main)."""
    # === Section 1: truncated history ===
    # The opening the run applies for each pair the file lists, said
    # under its row in whichever section it is (CA-ACB-11 / US-BASIS-04).
    _sizes = (_opening_sizes(txs, args.missing_history, yr, types, country)
              if args.missing_history and short_rows
              and (_walked is not None
                   or any(_covered(r) for r in short_rows)) else {})
    if short_rows:
        _P.heading(f"TRUNCATED HISTORY — positions go short (missing a "
                   f"buy): {len(short_rows)} pair(s)")
        if yr:
            # A pair whose symbol another taxable account of its ACB pool
            # trades in the year (Canada, s.47) distorts that account's
            # gain: it affects the year too (pooled_with).
            def _aff(r):
                return r.affects_year or bool(r.pooled_with)
            affects = [r for r in short_rows if _aff(r)
                       and not r.candidate.registered and not _covered(r)]
            covered = [r for r in short_rows if _aff(r)
                       and not r.candidate.registered and _covered(r)]
            sheltered = [r for r in short_rows if r.affects_year
                         and r.candidate.registered]
            # Touched in the year (a trade, a transfer, income) with no
            # row drawing on the missing basis: `tjs run` lists
            # these one by one too (MissingHistoryRow.year_listed).
            active = [r for r in short_rows if r.year_listed
                      and r not in affects and r not in covered
                      and r not in sheltered]
            ignorable = [r for r in short_rows if not r.year_listed]
            _P.para(f"{len(affects) + len(covered)} affect tax year {yr}"
                    + (f" ({len(covered)} covered by {mh_name})"
                       if covered else "")
                    + f"; {len(sheltered)} are in registered accounts; "
                    + (f"{len(active)} are active in {yr} without a "
                       f"sale drawing on the missing basis; "
                       if active else "")
                    + f"{len(ignorable)} do not.")
            from taxjson.lib.country import is_canada as _is_ca
            if country is not None and _is_ca(country) and any(
                    r.candidate.broker_says_closing for r in short_rows):
                # The run applies the reading already (CA-ACB-11,
                # CA-OPT-12; backlog TJ-5349).
                _P.para("As the run applies it: a sale the broker marks "
                        "closing (IB code C, RBC CLOSE CONTRACT) is "
                        "reported by hand, out of `tjs sum`, and adds no "
                        "short and no written contract.")
            if affects or covered or sheltered or active or ignorable:
                # The legend, before the tables (Essentials first).
                _P.line("PeakShort: the deepest short; FirstNeg: the day "
                        "it went short; InYr: this year's sales from it.")
            _print_section(f"AFFECTS {yr} - missing basis distorts this year's "
                           "gain; fix before filing:", affects, show_year_cols=True,
                           year=yr, sizes=_sizes, affects=True)
            # Pairs the missing-history file already covers (the run
            # applies them) are not work still to do (R1-339).
            _print_section(f"COVERED by {mh_name} - the run applies these "
                           f"openings; nothing more to do unless `tjs "
                           f"sum` lists the sale under manual reporting:"
                           if DETAILS else
                           f"COVERED by {mh_name} - the run applies these:",
                           covered, show_year_cols=True, sizes=_sizes)
            # A registered account has no reportable gain: listing its
            # rows under "distorts this year's gain" (and counting them
            # in the checklist) told the user to fabricate basis there
            # (audit S035-08). Their history still matters to the
            # cross-account loss rule, so they are listed apart.
            _print_section(_sheltered_title(yr, country), sheltered,
                           show_year_cols=True, sizes=_sizes)
            _print_section(f"ACTIVE IN {yr} - no {yr} sale draws on the "
                           f"missing basis, but the position trades, moves "
                           f"or pays income in {yr} (`tjs run` lists "
                           f"these):" if DETAILS else
                           f"ACTIVE IN {yr} - traded, but no {yr} sale "
                           f"draws on it:", active, show_year_cols=True,
                           year=yr, sizes=_sizes)
            _print_section(f"NOT relevant to {yr} - short only from other-year "
                           f"sales (or since drained), no {yr} activity; "
                           f"safe to ignore (`tjs find-missing-history "
                           f"--write-missing-history --outside-year` records "
                           f"them so the run stops listing them):"
                           if DETAILS else
                           f"NOT relevant to {yr} - no {yr} activity; safe "
                           f"to ignore:",
                           ignorable, show_year_cols=True, year=yr,
                           sizes=_sizes)
        else:
            _print_section("Short positions (all history):", short_rows,
                           show_year_cols=False, sizes=_sizes)


def _mh_zero_section(zero_rows, types, country, yr):
    """Section 2, the $0-cost corporate-action shares later sold, by
    their relevance to the tax year (main)."""
    # === Section 2: $0-cost corp-action acquisitions ===
    if zero_rows:
        _P.heading(f"$0-COST CORP-ACTION SHARES LATER SOLD — inflated gain: "
                   f"{len(zero_rows)} pair(s)")

        def _reg(r):
            return is_registered_account(r.account, types or None, country)
        rel = ([r for r in zero_rows if r.affects_year and not _reg(r)]
               if yr else zero_rows)
        shel = ([r for r in zero_rows if r.affects_year and _reg(r)]
                if yr else [])
        irr = [r for r in zero_rows if not r.affects_year] if yr else []
        if yr:
            _P.para(f"{len(rel)} affect tax year {yr}; {len(shel)} are in "
                    f"registered accounts; {len(irr)} do not.")
        _print_zero_section(
            (f"AFFECTS {yr} - sold this year against a $0 basis; the gain is "
             "overstated by the missing basis:") if yr
            else "Acquired at $0 cost and sold (all history):", rel,
            affects=bool(yr))
        if shel:
            _print_zero_section(_sheltered_title(yr, country), shel)
        if irr:
            _print_zero_section(
                f"NOT relevant to {yr} - sold in other years; safe to ignore:",
                irr)


def _mh_cost_rows(args, txs, types, country) -> int:
    """The returns of capital and cost adjustments on a security the books
    never held, or never as many units of as the row names, as the last
    run's gains passes say them (lib/empty_pool `missing_rows`; backlog
    TJ-6541): the ones that move the tax year, a registered account's, and the
    other years'. One of a pair already listed as affecting the year is
    that row's: the same purchase. Returns how many rows it shows."""
    from taxjson.lib.country import is_canada
    from taxjson.lib.empty_pool import missing_rows
    from taxjson.lib.readiness import PASS_ACROSS_MIRRORS
    if country is not None and not is_canada(country):
        return 0
    names = {t.account for t in txs if t.account and (not args.account or t.account in args.account)}
    rows = missing_rows(Path(args.files[0]).resolve().parent,
                        {a: bool((types or {}).get(a)) for a in names}, PASS_ACROSS_MIRRORS)
    listed = {(r["symbol"], r["account"]) for r in _FOUND.get("affects") or []}
    rows = [r for r in rows if (r.symbol, r.account) not in listed]
    yr = args.year
    reg = [r for r in rows if (types or {}).get(r.account)]
    mine = [r for r in rows if r not in reg and r.moves(yr)]
    rest = [r for r in rows if r not in reg and r not in mine]
    what = "a return of capital or cost adjustment, and no purchase in your files"

    def show(title, part):
        if part:
            _P.heading(title)
            _table(["Symbol", "Account", "Date", "Amount", "Row"],
                   [[r.symbol, r.account, r.day, r.amount, r.kind] for r in part])
    show(f"AFFECTS {yr} - {what}; fix before filing:" if yr else f"No purchase - {what}:", mine)
    for r in mine if yr else ():
        _found("affects", symbol=r.symbol, account=r.account, section="cost_row", why=None)
    show(f"SHELTERED - {what}: no reportable gain there:", reg)
    show(f"NOT relevant to {yr} - {what}, in another year (its return, and a later sale of "
         f"the same shares):", rest)
    if mine:
        _P.gap()
        _P.para("Add the older export that holds the purchase to inputs/<account>/, or enter it "
                "as a .tt BUYSELL line with its real date and cost; then `tjs run`. If you never "
                "held the security, the row's ticker or account is wrong: `tjs audit` shows it.")
    return len(rows)


def _mh_renamed(args, short_rows, zero_rows):
    """The broker's symbols of the rows' consolidated ones, from
    ticker.map (main)."""
    # The rows show the books' symbol — AFTER ticker.map — in the base
    # currency: ABC.TO / CAD for a short the broker booked as ABC.US
    # in USD (TOBASE ABC.US ABC.TO). A missing buy entered as reported lands on a listing the
    # broker never used and breaks the holdings hand-off (S049-01).
    _renamed = _rename_sources(args.ticker_map,
                               {r.candidate.symbol for r in short_rows}
                               | {r.symbol for r in zero_rows})
    if _renamed and not DETAILS:
        _P.gap()
        _pairs = [f"{t} <- {', '.join(srcs)}"
                  for t, srcs in sorted(_renamed.items())]
        _P.line("Enter a missing buy under the broker's symbol: "
                + "; ".join(_pairs[:2])
                + (f" +{len(_pairs) - 2} more" if len(_pairs) > 2 else ""))
    elif _renamed:
        _P.gap()
        _P.para("These symbols are ticker.map's consolidated names "
                "(amounts in the base currency); the broker booked them "
                "as: " + "; ".join(f"{t} <- {', '.join(srcs)}"
                                   for t, srcs in sorted(_renamed.items()))
                + ". Enter a missing buy under the broker's symbol and "
                  "currency, as the account labels it.")


def _mh_unbooked(args, short_rows, zero_rows) -> None:
    """The UNBOOKED rows of the last run that name a listed symbol, before
    the fixes: the shares may be theirs, no purchase missing (main;
    TJ-6645). Nothing outside a project."""
    root = _project_root(args.files[0])
    if root is None:
        return
    pairs = [(r.candidate.account, r.candidate.symbol) for r in short_rows]
    _UNBOOKED.extend(unbooked_naming(root, pairs + [(r.account, r.symbol) for r in zero_rows]))
    if _UNBOOKED:
        _P.gap()
        for line in unbooked_said(_UNBOOKED, details=DETAILS):
            _P.line(line)


def _mh_open_rows(short_rows, _covered, zero_rows, zero_held):
    """What is left to fix: the shorts an in-kind withdrawal or a late
    trade in a renamed ticker explains, whether any other short is open,
    and whether $0-cost shares are (main)."""
    # (registered rows included: their openings still feed the
    # cross-account loss walk)
    _open_rows = [r for r in short_rows
                  if (r.affects_year or r.pooled_with)
                  and not _covered(r)]
    # A short an in-kind withdrawal NOT booked explains: its fix is
    # the move's INKIND line, never the plan's purchase (backlog
    # TJ-0439).
    _ik_rows = [r for r in _open_rows
                if _in_kind_of(r.candidate) is not None]
    # A short an undeclared late trade in a renamed ticker makes:
    # its fix is the .tt RENAME line, never a purchase (TJ-0442).
    _late_rows = [r for r in _open_rows if r not in _ik_rows
                  and _late_of(r.candidate) is not None]
    _short_open = (len(_ik_rows) + len(_late_rows)
                   < len(_open_rows))
    _zero_open = (any(r.affects_year for r in zero_rows)
                  or bool(zero_held))
    return _ik_rows, _late_rows, _short_open, _zero_open


def _mh_fix_acts(short_rows, _covered, _ik_rows, _late_rows, _short_open, _zero_open, _cost):
    """The fixes, one line each, without --details (main)."""
    _P.gap()
    _ib = [r for r in short_rows
           if (r.affects_year or r.pooled_with) and not _covered(r)
           and getattr(r.candidate, 'broker_basis', None)
           and not str(r.candidate.symbol).startswith(
               FUTURES_PREFIXES)]
    if _ib:
        _P.line(_act(f"IB states the cost of {len(_ib)} sale(s): "
                     f"draft the purchase",
                     "tjs find-missing-history --write-purchases"))
    if _ik_rows:
        from taxjson.lib.out import act_list as _act_list
        _P.line(_act_list(
            "In-kind withdrawal NOT booked: add its INKIND "
            "line, not a purchase",
            sorted({r.candidate.symbol for r in _ik_rows}),
            "tjs run --details"))
    if _late_rows:
        from taxjson.lib.out import act_list as _act_list
        _P.line(_act_list(
            "Trades after a rename: declare them, not a purchase",
            sorted({r.candidate.symbol for r in _late_rows}),
            "tjs renames"))
    if _short_open:
        _P.line(_act("Add each AFFECTS row's purchase before "
                     "filing" if not (_ik_rows or _late_rows) else
                     "Add each other AFFECTS row's purchase "
                     "before filing",
                     "tjs find-missing-history --details"))
    if _zero_open:
        _P.line(_act(f"Give the $0-cost shares their {_cost}",
                     "tjs find-missing-history --details"))


def _mh_fix_steps(_ik_rows, _late_rows, _short_open, _zero_open, country, _cost):
    """The fixes, step by step, with --details (main)."""
    if _ik_rows:
        _P.gap()
        _P.para(f"{len(_ik_rows)} row(s) an in-kind withdrawal NOT "
                f"booked explains ("
                + ", ".join(sorted({r.candidate.symbol
                                    for r in _ik_rows}))
                + "): add the INKIND line the in-kind warning of "
                "`tjs run --details` names, with the fair market "
                "value on the withdrawal date; then `tjs run`.")
    if _late_rows:
        _P.gap()
        _P.para(f"{len(_late_rows)} row(s) a trade after a rename "
                f"makes ("
                + ", ".join(sorted({r.candidate.symbol
                                    for r in _late_rows}))
                + "): the purchase is in your files under the old "
                "ticker. Add the .tt RENAME line `tjs renames` "
                "prints (`late=fold`, or `late=separate` for another "
                "security); then `tjs run`.")
    if _short_open:
        _P.gap()
        _P.line("A short sale you made and have not covered also shows "
                "here: no purchase is missing, and it is in no total "
                "until it is covered.")
        _P.line("To fix a sale with no purchase in your files, in this "
                "order:")
        for item in (
                "1. Add an older export that holds the purchase to "
                "inputs/<account>/.",
                "2. Or enter the purchase as a .tt BUYSELL line with its "
                "real date and cost; `--write-purchases` drafts these "
                "from IB's Basis or a transfer's book value, to review.",
                "3. Only when it cannot be recovered: `tjs "
                "find-missing-history --write-missing-history` in the "
                "project writes .tt OPENING cost=unknown lines into "
                "inputs/<account>/missing_history.tt — review them, "
                "then `tjs run` (it reads them); those sales leave "
                "the totals and are reported by hand."):
            _P.para(item, "  ", "     ")
    if _zero_open:
        _print_zero_fix(country, _cost)
    _P.gap()
    _P.para(_WALK_THROUGH)


@guard_main("taxjson-missing-history")
def main(argv: Optional[List[str]] = None, *, said: Optional[Said] = None) -> Any:
    args = with_said(_mh_args(argv), said)
    global _P, DETAILS, _IK_W, _LATE, _FOUND, _UNBOOKED
    _P = _Printer(quiet=args.json)
    _FOUND, _UNBOOKED = {}, []
    DETAILS = bool(args.details)
    _IK_W = _in_kind_withdrawals(args.in_kind) if args.in_kind else {}
    _LATE = {}
    for _a, _s, _d, _n in args.late_rename:
        _LATE.setdefault((_s.upper(), _a), []).append((_d[:10], _n))
    for _v in _LATE.values():
        _v.sort()
    if args.phantoms_old and not args.missing_history:
        args.missing_history = args.phantoms_old
    mh_name = "missing_history.tt"      # what the report names the lines by

    txs, failed = _load_all(args.files)
    if txs:
        # A stock dividend the gains engine booked on a short, as it booked
        # it: the short grew, no $0-cost shares, none held (its gains files'
        # stock_dividends_owed; CA-STKDIV-02 / US-STKDIV-06, TJ-5281).
        from taxjson.lib.missing_history import owed_reading, owed_stock_dividends
        txs = owed_reading(txs, owed_stock_dividends(
            Path(args.files[0]).resolve().parent,
            accounts={t.account for t in txs if t.account}))
    if not txs:
        _out.put("No transactions loaded.", file=sys.stderr)
        # An input that could not be read is exit 2, not the 'finding'
        # code (A2-0164).
        return EXIT_INPUT if failed else EXIT_FAILURE
    if args.account:
        # An --account no row carries (a typo, the wrong case) filtered
        # every finding away and printed the all-clear (audit S035-07).
        present = sorted({t.account for t in txs if t.account})
        absent = [a for a in args.account if a not in present]
        if absent:
            many = "account" if len(absent) == 1 else "accounts"
            _diag(f"taxjson-missing-history: error: no row carries "
                  f"{many} {', '.join(repr(a) for a in absent)} (accounts "
                  f"in the books: {', '.join(present) or 'none'})",
                  file=sys.stderr)
            # (several named: a list refused, exit 1 as `tjs` refuses one)
            return EXIT_INPUT if len(args.account) == 1 else EXIT_FAILURE
    unchecked = _mh_unchecked(failed, args)

    def _incomplete(rc):
        # Every report ends here: --json prints its document.
        if args.json:
            _json_report(args, unchecked)
        if not unchecked:
            return rc
        _P.gap()
        _P.para(f"INCOMPLETE: not checked: {', '.join(unchecked)} — "
                f"missing basis there is not reported.", "", "  ")
        _out.put(f"taxjson-missing-history: {len(unchecked)} input(s) not "
                 f"checked: {', '.join(unchecked)}", file=sys.stderr)
        return 1

    links, linked_old, linked_new = _mh_links(txs, args)

    # --- 1. Truncated history (positions go negative) ---
    # The project's configured account types and tax_date basis, when
    # the base files sit in a project (audit S076-08, S075-16).
    from taxjson.lib.missing_history import account_types_near, tax_date_near
    types = account_types_near(args.files[0])
    from taxjson.lib.country import CountryError
    try:
        basis = tax_date_near(args.files[0])
    except CountryError as e:
        _out.put(f"taxjson-missing-history: taxjson.toml: {e}", file=sys.stderr)
        return EXIT_INPUT
    country, _cost, basis = _mh_country(args, basis)
    journal = _mh_journal(args, txs)
    txs = _mh_drop_covers(args, txs, types, country)
    if args.write_purchases is not None:
        return _write_purchases(args, txs, country=country, basis=basis,
                                types=types, journal=journal,
                                unchecked=unchecked)
    broker_shorts, candidates = _mh_candidates(txs, args, types, journal, country)
    # Canada: the other taxable accounts of a symbol's ACB pool that
    # trade it in the year (lib/missing_history.year_pool) — the same
    # test `tjs run` lists a short on its console by.
    from taxjson.lib.missing_history import year_pool
    short_rows = _mh_short_rows(year_pool, txs, candidates, args, country, types, basis,
                                journal, linked_old)

    covers, stale, complete, stale_pairs = _mh_covers_stale(txs, args, basis, journal, types,
                                                            mh_name, country)

    zero_declared, zero_rows, zero_held = _mh_zero(args, txs, basis, country, linked_new, types)

    _mh_print_found(args, broker_shorts, stale_pairs, mh_name, stale, complete, covers,
                    zero_held, _cost, zero_declared, country=country)

    if not short_rows and not zero_rows and not links:
        _cost_shown = _mh_cost_rows(args, txs, types, country)
        scope = f" ({_accounts_shown(args)})" if args.account else ""
        if zero_held and not DETAILS:
            _P.gap()
            _P.line(_act(f"Give the $0-cost shares their {_cost} before "
                         f"they are sold",
                         "tjs find-missing-history --details"))
        elif zero_held:
            _print_zero_fix(country, _cost)
            _P.gap()
            _P.para(_WALK_THROUGH)
        if stale or covers or complete or zero_held or _cost_shown:
            return _incomplete(EXIT_OK)
        if unchecked:
            _P.gap()
            _P.para(f"No missing-cost-basis issues found{scope} in the "
                    f"books that loaded.")
            return _incomplete(EXIT_OK)
        _P.gap()
        _P.para(f"No missing-cost-basis issues found{scope}: no negative "
                "holdings, no $0-cost corp-action shares sold, no mergers.")
        return _incomplete(EXIT_OK)

    yr = args.year
    _ph, _walked, _logged = _mh_covered_by(args, yr, short_rows, txs, types, journal, basis,
                                           year_pool, country)

    def _covered(r) -> bool:
        c = r.candidate
        key = (str(c.symbol).upper(), str(c.account).lower())
        if key in _ph and key not in _logged:
            return True
        if _walked is not None and (r.affects_year or r.pooled_with):
            return key not in _walked
        return key in _ph

    _mh_links_section(links, _cost)
    _mh_truncated(txs, args, yr, types, short_rows, _walked, _covered, mh_name, country)

    _mh_zero_section(zero_rows, types, country, yr)
    _mh_cost_rows(args, txs, types, country)
    _mh_renamed(args, short_rows, zero_rows)
    _mh_unbooked(args, short_rows, zero_rows)

    if (yr and (any((r.affects_year or r.pooled_with) and not _covered(r)
                    for r in short_rows)
                or any(r.affects_year for r in zero_rows) or zero_held)):
        _ik_rows, _late_rows, _short_open, _zero_open = _mh_open_rows(short_rows, _covered,
                                                                      zero_rows, zero_held)
        if not DETAILS:
            _mh_fix_acts(short_rows, _covered, _ik_rows, _late_rows, _short_open, _zero_open,
                         _cost)
            return _incomplete(EXIT_OK)
        _mh_fix_steps(_ik_rows, _late_rows, _short_open, _zero_open, country, _cost)
    return _incomplete(EXIT_OK)


if __name__ == "__main__":
    sys.exit(main())
