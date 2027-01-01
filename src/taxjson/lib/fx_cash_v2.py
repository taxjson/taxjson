"""FX-on-cash ledger v2 — OPT-IN, UNDER AUDIT (tax-logic CA-FX-07 /
US-FX-03).

The method (the same strict one as the default ledger): foreign currency
is property; every spend of it is a disposition; one pooled average cost
per currency across the taxable accounts; a day's rate is the Bank of
Canada's (the project's FX history). What v2 adds is its INPUT and its
refusals:

* conversions are dispositions/acquisitions at the base-currency amount
  actually paid or received (lib/cash_events FXCONV);
* a move between two of your own accounts in the books (`own`) is not a
  disposition: the units and their cost stay in the taxpayer-wide pool
  the whole time, in transit too (only where they sit changes; the
  units in transit are tracked apart, to match the arrival and to
  reconcile each account);
* money from outside the books needs a declared cost (`cost=`), or the
  day's rate when you say so (`spot` on the line, or [settings]
  fx_cash_inflow_cost = "spot"); money leaving them is declared too:
  `kept` (still yours elsewhere: it leaves at its cost, no gain),
  `proceeds=` or `spot` (converted or spent: a disposition);
* a negative balance in a broker account is a DEBT in that currency:
  borrowing values the borrowed units at the day's rate, and paying the
  debt back realises the FX move on it (what the borrowed units were
  worth when borrowed, less what repaying them cost);
* the year opens with the pool carried from the prior year's close
  (close-year records it) or a CASHOPEN line;
* each account's running balance is reconciled to the statement
  balances (IB Cash Report, Kraken ledger balances, CASHBAL lines).

It REFUSES instead of guessing: a missing opening pool, an undeclared
move, a reconciliation gap beyond TOL, an account with in-year activity
and no balance to reconcile it, an overdraft in an account that does not
reconcile, an FX rate missing — each one listed (date, book, amount);
the status is then `not_computed` and there is no reportable figure.
Even a clean result is labelled "v2 (opt-in, under audit)".

Dates: every event is walked on its SETTLEMENT date (the rate and the
tax year, as the default ledger); statement balances are trade-date
balances, so a check adds back what was traded but not yet settled.
CASHOPEN is the SETTLED balance at the start of Jan 1. The cash each
book holds day by day (`holdings`, for `tjs t1135`) is given on the
project's tax_date basis: on trade dates (`holdings_basis="trade"`)
each leg traded and not yet settled has moved (_on_trade_dates), as the
securities it bought or sold have.
"""
from __future__ import annotations

import math
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Tuple

from taxjson.model import money as M
from taxjson.model.evidence import parse_commission_refunds

LABEL = "v2 (opt-in, under audit)"
_COMPLETE = "complete"          # lib/cash_lines.COMPLETE
# Units of the currency a statement balance may differ from the ledger's
# by (IB rounds each line to the cent; a few hundred rows of rounding).
TOL = 1.00
_EPS = 1e-6
# Rows a statement dates but does not time (their `time` is a parser's
# placeholder): no moment to set against a conversion's clock (_moment).
_NO_CLOCK_ACTIONS = frozenset({"DIVIDEND", "DIVIDEND_IN_LIEU", "TAX",
                               "INTEREST", "FEE"})
# An own arrival that settles before its departure (the receiving
# broker credits the move first) is walked on that departure when it
# settles within this many days and its account holds the units until
# it leaves (backlog TJ-0067).
OWN_EARLY_DAYS = 7

RateOf = Callable[[str, str], Optional[float]]


def _declarations(events: List[Dict[str, Any]], lines: List[Dict[str, Any]],
                  base: str, year: int, problems: List[Dict[str, Any]],
                  carry: Optional[Dict[str, Any]] = None) -> List[str]:
    """The .tt CASHMOVE lines and the crypto-sends decisions set against
    the brokers' moves (lib/cash_events `apply_declarations`), then what
    they declare wrongly, added to `problems` or returned as warnings:

    - a line that declares no broker move and fits a Kraken Hybrid Earn
      row of cash (`parked_lines`). It was written when the row was read
      as cash leaving or coming in; the row is a move within Kraken, so
      the line moves cash that never moved. Dated in `year`, the year
      computed: a problem, and the line is marked `matched`, so it is
      not walked as a move of its own (with it the figure is another
      one; the ledger gives none until it is removed, backlog TJ-4951).
      Dated in an earlier year: not this year's to refuse (the year is
      not walked here, and its line must not stop this one); a warning
      says what the line is and that removing it changes that year, and,
      only when this year opens from the close of the year before
      (`carry`), that the pool it opens with was computed with the
      line. A later year's: that year's to say;
    - the lines of `year` that fit both a cash move and a Hybrid Earn
      row, or whose `row=` names no move (lib/cash_events
      `refused_lines`): a problem naming every line alike and the rows,
      the lines not walked. Nothing chooses between the rows. Those of
      an earlier year: a warning, as for a line written for a Hybrid
      Earn row (`_earlier_year`);
    - a move of `year` that is a stablecoin send the account's sends.json
      decides one way and a .tt line declares the other (`send_conflict`;
      backlog TJ-4953): a problem naming both. Nothing chooses between
      them."""
    from taxjson.lib import cash_events as CE
    CE.apply_declarations(events, lines, base)
    warnings: List[str] = []
    carried = bool(carry and not carry.get("problem") and carry.get("books"))
    for kind, lns, text in CE.refused_lines(lines, base):
        yr = str(lns[0]["date"])[:4]
        if yr == str(year):
            for ln in lns:
                ln["matched"] = True                # refused: not walked
            hit = lns[0].get("parked") or lns[0].get("refund") or {}
            problems.append(_p(
                "parked" if kind == "parked" else "declared",
                text + (f": {CE.parked_fix(lns[0])}" if kind == "parked" else ""),
                lns[0]["date"], hit.get("book") or lns[0].get("book") or "",
                str(lns[0]["currency"]).upper(), lns[0]["amount"]))
        elif yr < str(year):
            warnings.append(_earlier_year(kind, len(lns), text, yr, year, carried))
    for ev in events:
        if ev["kind"] == "CASHMOVE" and ev.get("send_conflict") \
                and str(ev["settle"])[:4] == str(year) \
                and str(ev["currency"]).upper() != base:
            problems.append(_p(
                "sends", CE.send_conflict_text(ev), ev["settle"], ev.get("book") or "",
                str(ev["currency"]).upper(), ev["amount"]))
    return warnings


def _earlier_year(kind: str, n: int, text: str, yr: str, year: int, carried: bool) -> str:
    """The warning for .tt CASHMOVE lines of the earlier year `yr` that
    its own ledger refuses (`text`: what is said of them; `kind` "parked",
    a line written for a Kraken Hybrid Earn row, which is removed; else
    lines that fit two rows or name none, which are put right): not this
    year's to refuse, and what changing them changes (`carried`: this
    year opens from the recorded close of the year before)."""
    one = n == 1
    the, it, is_ = ("the line", "it", "is") if one else ("the lines", "them", "are")
    does = "does" if one else "do"
    fix = (("Removing", "removing") if kind in ("parked", "refund")
           else ("Correcting", "correcting"))
    after = "and each year after it " if int(yr) < year - 1 else ""
    return (f"{text}. {the.capitalize()} {is_} of {yr}, which is not walked here" + (
        f", so {it if one else 'they'} {does} not stop {year}; the pool {year} opens with "
        f"comes from the close of {year - 1}, which was computed with {the}. {fix[0]} "
        f"{the} changes {yr} and what its close carries forward: compute and "
        f"close {yr} {after}again" if carried else
        f": {it if one else 'they'} {does} not stop {year} and "
        f"{'changes' if one else 'change'} nothing in it ({year} does not "
        f"open from a recorded close). {yr}'s own ledger refuses {the}; "
        f"{fix[1]} {it} changes {yr}: compute {yr} again")
        + f" and, if {yr} is filed, see `tjs check-filed`")


def _asked(o: Dict[str, Any], cur: str, amt: float, base: str) -> str:
    """What the ledger says of a move nothing declares: the row, and the
    .tt CASHMOVE line to add. The line carries its `row=` where one
    without it would fit a Kraken Hybrid Earn row of that day and amount
    as well and be refused (lib/cash_events `row_needed`), so the line
    is taken as it is copied (review round 4)."""
    from taxjson.lib.cash_lines import row_token
    row = f" {row_token(str(o.get('where')))}" if o.get("row_needed") else ""
    return (f"{o['book']}: {M.shown(amt, 2):+,.2f} {cur} "
            f"{'came in' if amt > 0 else 'went out'} on {o['sd']} "
            f"({o.get('desc') or 'a cash move'}, "
            f"{o.get('where')}) and nothing says what it was — "
            f"add `CASHMOVE {o['td']} {cur} {M.shown(amt, 2):.2f} "
            + (f"cost=<what it cost in {base}>{row}` (or own / spot)" if amt > 0 else
               f"kept{row}` (still yours elsewhere; or proceeds=<{base}> / spot / own)")
            + f" to a .tt of {o['book'].split('/', 1)[0]}"
            + (" (with its row=: a Kraken Hybrid Earn row of that day and amount takes "
               "no line, and a line without row= fits both)" if row else "")
            + _unclear_send(o))


def _unsure(recon: List[Dict[str, Any]]) -> List[str]:
    """A warning per statement balance that reconciles and that its
    broker's parse is not sure of (a CASHBAL event's `unsure`: a Kraken
    balance read from rows of one second in the file's order while their
    balances do not settle which came last, lib/brokerages/kraken
    `_kr_place`). One that does not reconcile says so in its gap line,
    which quotes the same source; one that does would otherwise say it
    nowhere, and a balance that agrees with the ledger by another order
    of those rows is the check a missing row slips through (review
    round 4)."""
    return [f"{r['book']} {r['currency']}: the statement balance at the end of {r['date']} "
            f"({M.shown(r['statement'], 2):,.2f}) reconciles, and may not be the balance at "
            f"the end of that day ({r['source']})"
            for r in recon if r.get("unsure") and r["ok"]]


def _gap_text(book: str, cur: str, c: Dict[str, Any], led: float, gap: float,
              source: str) -> str:
    """What a statement balance that does not reconcile says. One read
    from the balance an export OPENS a wallet at, after rows that are
    missing from the exports read (a CASHBAL's `opens`: lib/brokerages/
    kraken `_kr_wallet_at`), is said as that: no statement gave a balance
    at the end of that day (review round 2, P3)."""
    over = (f"gap {M.shown(gap, 2):+,.2f}, over the {M.shown(TOL, 2):.2f} tolerance")
    if c.get("opens"):
        return (f"{book} {cur}: {c['opens']} — rows between the two are missing from the "
                f"exports read. The account's balance from that opening is "
                f"{M.shown(c['balance'], 2):,.2f} where the ledger has {M.shown(led, 2):,.2f} "
                f"at the end of {c['date']} ({over}): add the ledger export that holds "
                f"the rows between ({source})")
    return (f"{book} {cur}: the statement balance at "
            f"the end of {c['date']} is {M.shown(c['balance'], 2):,.2f}, the "
            f"ledger's {M.shown(led, 2):,.2f} ({over}) — a conversion, deposit or "
            f"withdrawal the ledger does not see ({source})")


def _unclear_send(o: Dict[str, Any]) -> str:
    """What an undeclared move's question adds when the account's
    sends.json decides a send alike to it and nothing says which row
    each decision is of (lib/cash_events `send_decisions`): none is
    taken (backlog TJ-4953)."""
    if not o.get("send_unclear"):
        return ""
    return (f" (the account's sends.json has a decision for a send alike to this one — "
            f"{o['send_unclear']} — and nothing says which row each decides, so none is "
            f"taken)")


def _p(kind: str, text: str, date: str = "", book: str = "",
       currency: str = "", amount: Optional[float] = None) -> Dict[str, Any]:
    return {"kind": kind, "date": date, "book": book or "",
            "currency": currency, "amount": (M.shown(amount, 2)
                                              if amount is not None
                                              else None),
            "text": text}


def _finite(v: Any) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def close_problem(close: Any, year: Any) -> Optional[str]:
    """What is wrong with a lock's `fx_cash_v2` close (the next year's
    opening pool, CA-FX-07), else None: the shape close-year writes — a
    table naming its year (the lock's), books that are tables of
    currencies, each with finite units and cost. The one lock check
    (filed_locks.lock_damage) applies it, so check-filed no longer
    calls a lock OK whose close the next year's ledger refuses (backlog
    TJ-0068)."""
    if not isinstance(close, dict) or not isinstance(close.get("books"),
                                                     dict):
        return "fx_cash_v2 is not a table of books"
    if year is not None and close.get("year") != year:
        return (f"fx_cash_v2 is the close of {close.get('year')!r}, not "
                f"{year}")
    for book, curs in close["books"].items():
        if not isinstance(curs, dict):
            return f"fx_cash_v2.books.{book} is not a table of currencies"
        for cur, v in curs.items():
            if not isinstance(v, dict) or not _finite(v.get("units")) \
                    or not _finite(v.get("cost")):
                return (f"fx_cash_v2.books.{book}.{cur} has no finite "
                        f"units and cost")
    # Own moves in transit at the close (backlog TJ-0656).
    tr = close.get("transit")
    if tr is not None:
        if not isinstance(tr, dict):
            return "fx_cash_v2.transit is not a table of currencies"
        for cur, v in tr.items():
            if not isinstance(v, dict) or not _finite(v.get("units")) \
                    or not _finite(v.get("cost")):
                return (f"fx_cash_v2.transit.{cur} has no finite units "
                        f"and cost")
    # Own moves whose arrival came first (backlog TJ-1076).
    eo = close.get("early_out")
    if eo is not None:
        if not isinstance(eo, dict):
            return "fx_cash_v2.early_out is not a table of books"
        for book, curs in eo.items():
            if not isinstance(curs, dict):
                return (f"fx_cash_v2.early_out.{book} is not a table of "
                        f"currencies")
            for cur, v in curs.items():
                if not isinstance(v, dict) or not _finite(v.get("units")):
                    return (f"fx_cash_v2.early_out.{book}.{cur} has no "
                            f"finite units")
    # The payments at an assumed withholding rate its cost rests on, as
    # the next year's carry checks them (backlog TJ-6178).
    bad = _assumed_close_problem(close)
    if bad:
        return f"fx_cash_v2.{bad}"
    return None


def _book_parts(book: str) -> Tuple[str, str, str, str]:
    """(label, broker, short, prefix) of a book name `label/short[:prefix]`
    (lib/cash_events.book_name); the broker's long name is "" for a book
    kept by hand."""
    from taxjson.lib.cash_events import BROKER_SHORT
    label, _, rest = book.partition("/")
    short, _, pre = rest.partition(":")
    long_ = {v: k for k, v in BROKER_SHORT.items()}.get(short, "")
    return label, long_, short, pre


def _book_account(books: Any, book: str) -> Optional[str]:
    """The hashed broker account of `book` when the books tell it (one
    account of that broker in the folder, or the one the name's prefix
    picks), else None."""
    if books is None or not hasattr(books, "seen"):
        return None
    label, broker, _short, pre = _book_parts(book)
    accts = sorted(a for a in books.seen.get(label, {}).get(broker, set())
                   if a) if broker else []
    if pre:
        hit = [a for a in accts if a.startswith(pre)]
        return hit[0] if len(hit) == 1 else None
    return accts[0] if len(accts) == 1 else None


def _carried_book(book: str, books: Any, acct: Optional[str],
                  carried: Any = ()) -> Tuple[Optional[str], str]:
    """This year's name of a book carried from the prior year's close,
    and why it differs ("" when it does not); (None, why) when it
    cannot be told. lib/cash_events.Books names a broker's book by its
    account only while the account folder holds several accounts of
    that broker, so a book is renamed when a second account appears or
    one goes: the carried `margin/questrade` matched none of this year's
    `margin/questrade:3f2a` / `:9c41`, and a CASHOPEN for the right one
    was added to the carried balance instead of replacing it (2026-10
    audit C05). The account the close recorded (`accounts`, written
    since then) names the book for certain; else the prefix in the
    carried name; a bare name among several accounts is ambiguous."""
    if books is None or not hasattr(books, "seen"):
        return book, ""
    label, broker, short, pre = _book_parts(book)
    accts = sorted(a for a in books.seen.get(label, {}).get(broker, set())
                   if a) if broker else []
    if not broker or not accts:
        return book, ""         # kept by hand, or no file of the broker
    names = sorted(books.name(label, broker, a) for a in accts)
    if acct:
        if acct in accts:
            name = books.name(label, broker, acct)
            return name, ("" if name == book else
                          f"{label} holds {len(accts)} {short} accounts "
                          f"now ({', '.join(names)})" if len(accts) > 1
                          else f"the only {short} account of {label} now")
        # Its account has no file this year while another of the broker
        # has: kept apart under its own name, never mixed into theirs —
        # as long as tells it from this year's accounts and the other
        # carried ones (`carried`, lib/cash_events.Books' rule): four
        # characters named it as an account whose hash shares them,
        # and its balance was dropped as replaced (backlog TJ-0834).
        from taxjson.lib.cash_events import _short_width
        width = _short_width(set(accts) | {acct} | {
            a for a in carried if a})
        return f"{label}/{short}:{acct[:width]}", (
            f"its account has no file in {label} this year; "
            f"{', '.join(names)} is another {short} account")
    if book in names:
        return book, ""
    if pre:
        hit = [a for a in accts if a.startswith(pre)]
        if len(hit) == 1:
            return books.name(label, broker, hit[0]), (
                f"the only {short} account of {label} now"
                if len(accts) == 1 else
                f"{label} holds {len(accts)} {short} accounts now")
        return None, (f"{label} holds {len(accts)} {short} account(s) "
                      f"({', '.join(names)}), none or several starting "
                      f"with {pre}")
    return None, (f"{label} now holds {len(accts)} {short} accounts "
                  f"({', '.join(names)}) where it had one")


def _carry_openings(carry: Dict[str, Any],
                    opening: Dict[Tuple[str, str], Dict[str, Any]],
                    books: Any, base: str, year: int,
                    problems: List[Dict[str, Any]],
                    transit_in: Optional[Dict[str, Dict[str, float]]] = None,
                    early_in: Optional[Dict[Tuple[str, str], float]] = None
                    ) -> Tuple[int, List[str]]:
    """The prior year's close into `opening` (a CASHOPEN for the same
    book and currency replaces its entry). Returns (books carried,
    notes). Refused, never guessed (2026-10 audit C02-C05): a record
    that could not be read (`carry["problem"]`, from
    pipeline/run._fx_cash_carry), costs in another base currency, a
    units or cost value that is not a finite number, or one a CASHOPEN
    line could not give (lib/cash_lines.opening_problem: a cost below
    zero, a cost on no units), and a carried book this year's books
    cannot place (_carried_book) unless a CASHOPEN for one of the
    broker's books takes its place. `early_in` {(book, currency): units}:
    the units of an own move whose arrival the close walked and whose
    departure settles this year (the close's `early_out`; backlog
    TJ-1076)."""
    from taxjson.lib.cash_lines import opening_problem
    notes: List[str] = []
    y0 = f"{year}-01-01"
    cy = carry.get("year")
    src = f"close of {cy}"
    # The record the close came from: [settings] prior_year_record may
    # name another file than filed/<year>.json (backlog TJ-0068).
    rec = carry.get("record") or f"filed/{cy}.json"
    repair = (f"the prior-year record is damaged: restore {rec} "
              f"from git or re-close {cy} with this ledger")
    # A record of the other country, or costs in another base
    # currency, cannot open this year; its advice is to open the year
    # with CASHOPEN lines, and with them the record is noted, not a
    # problem (backlog TJ-0022: the refusal stayed with the lines in).
    if carry.get("problem"):
        if carry.get("foreign") and opening:
            notes.append(str(carry["foreign"]))
            return 0, notes
        problems.append(_p("carry", str(carry["problem"])))
    ccur = str(carry.get("currency") or "").upper()
    if ccur and ccur != base:
        if opening:
            notes.append(f"{src}: its costs are in {ccur}, not this "
                         f"project's {base}: not carried — the year opens "
                         f"from its CASHOPEN lines")
            return 0, notes
        problems.append(_p(
            "carry", f"{src}: its costs are in {ccur}, and this project's "
            f"base currency is {base} — a pool carried from a project of "
            f"another base currency cannot open this year; if {base} is "
            f"wrong set [settings] base_currency, else open the year with "
            f"CASHOPEN lines (docs/settings.md)", y0, "", ccur))
        return 0, notes
    accounts = carry.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
    cbooks = carry.get("books")
    if not isinstance(cbooks, dict):
        problems.append(_p("carry", f"{src}: its books are not a table — "
                           f"{repair}", y0))
        return 0, notes
    # Own moves in transit at the close (TJ-0656): into the pool, to be
    # matched by their arrival this year.
    tr = carry.get("transit")
    if tr is not None and not isinstance(tr, dict):
        problems.append(_p("carry", f"{src}: its transit is not a table "
                           f"of currencies — {repair}", y0))
    for cur, v in (tr.items() if isinstance(tr, dict) else ()):
        cur = str(cur).upper()
        if not isinstance(v, dict) or not _finite(v.get("units")) \
                or not _finite(v.get("cost")) or float(v["units"]) < 0 \
                or float(v["cost"]) < 0:
            problems.append(_p(
                "carry", f"{src}: {cur} in transit carries {v!r} — units "
                f"and cost must be finite numbers, not below zero; "
                f"{repair}", y0, "", cur))
            continue
        if transit_in is not None and float(v["units"]) > _EPS:
            transit_in[cur] = {"units": float(v["units"]),
                               "cost": float(v["cost"])}
            notes.append(f"{src}: {M.shown(float(v['units']), 2):,.2f} {cur} were "
                         f"in transit between your own accounts (cost "
                         f"{M.shown(float(v['cost']), 2):,.2f} {base}) — carried, to "
                         f"arrive this year")
    carried = 0
    for book, curs in cbooks.items():
        book = str(book)
        if not isinstance(curs, dict):
            problems.append(_p("carry", f"{src}: {book} is not a table of "
                               f"currencies — {repair}", y0, book))
            continue
        lb = _book_parts(book)[:2]
        target, why = _carried_book(
            book, books, accounts.get(book),
            [str(a) for b, a in accounts.items()
             if _book_parts(str(b))[:2] == lb])
        if target is not None and target != book:
            notes.append(f"{src}: {book} is {target} this year ({why}) — "
                         f"carried under that name")
        for cur, v in curs.items():
            cur = str(cur).upper()
            if not isinstance(v, dict) or not _finite(v.get("units")) \
                    or not _finite(v.get("cost")):
                shown = ({k: v.get(k) for k in ("units", "cost")}
                         if isinstance(v, dict) else v)
                problems.append(_p(
                    "carry", f"{src}: {book} {cur} carries {shown!r} — "
                    f"units and cost must be finite numbers; {repair}",
                    y0, book, cur))
                continue
            units, cost = float(v["units"]), float(v["cost"])
            # The rule a CASHOPEN line is held to (a cost below zero, a
            # cost on no units): a close never writes either, so the
            # record was damaged or edited (2026-10-25 audit year-end#2).
            unsound = opening_problem(units, cost)
            if unsound:
                problems.append(_p(
                    "carry", f"{src}: {book} {cur} carries {M.shown(units, 2):,.2f} "
                    f"{cur} at a cost of {M.shown(cost, 2):,.2f} {base} — as on a "
                    f"CASHOPEN line, {unsound}; {repair}",
                    y0, book, cur, units))
                continue
            if target is None and abs(units) <= _EPS \
                    and abs(cost) <= _EPS:
                continue        # a zero book: nothing to place
            if target is None:
                mine = sorted(k for k in opening
                              if k[1] == cur and k[0].startswith(f"{book}:"))
                if mine:
                    notes.append(
                        f"{', '.join(opening[k]['source'] for k in mine)}: "
                        f"CASHOPEN for {', '.join(k[0] for k in mine)} "
                        f"{cur} replaces the prior year's carried balance "
                        f"of {book} ({why})")
                    continue
                label = book.split("/", 1)[0]
                problems.append(_p(
                    "carry", f"{src} carries {M.shown(units, 2):,.2f} {cur} (cost "
                    f"{M.shown(cost, 2):,.2f} {base}) for {book}, and {why} — which "
                    f"of them held it the record does not say: add "
                    f"`CASHOPEN {y0} {cur} {M.shown(units, 2):.2f} {M.shown(cost, 2):.2f} "
                    f"at={book.split('/', 1)[1]}:<the first letters of its "
                    f"book>` to a .tt of {label} (it replaces the carried "
                    f"balance)", y0, book, cur, units))
                continue
            k = (target, cur)
            if k in opening and opening[k].get("carried_from"):
                # Two carried books placed in one (never a CASHOPEN
                # line's replacement, backlog TJ-0834): refused.
                problems.append(_p(
                    "carry", f"{src} carries {cur} for both "
                    f"{opening[k]['carried_from']} and {book}, and both "
                    f"are {target} this year — add a `CASHOPEN {y0} "
                    f"{cur} <units> <cost>` line for each book this year "
                    f"to a .tt of {target.split('/', 1)[0]}", y0, target,
                    cur, units))
                continue
            if k in opening:
                notes.append(f"{opening[k]['source']}: CASHOPEN for "
                             f"{target} {cur} replaces the prior year's "
                             f"carried balance")
                continue
            opening[k] = {"units": units, "cost": cost, "source": src,
                          "carried_from": book}
            if accounts.get(book):
                opening[k]["account"] = str(accounts[book])
            carried += 1
    # Own moves whose arrival the close walked and whose departure
    # settles this year (TJ-1076): the units are the receiving account's,
    # and the sender's statement still shows them until the departure.
    eo = carry.get("early_out")
    if eo is not None and not isinstance(eo, dict):
        problems.append(_p("carry", f"{src}: its early_out is not a table "
                           f"of books — {repair}", y0))
    for book, curs in (eo.items() if isinstance(eo, dict) else ()):
        book = str(book)
        if not isinstance(curs, dict):
            problems.append(_p("carry", f"{src}: early_out {book} is not a "
                               f"table of currencies — {repair}", y0, book))
            continue
        lb = _book_parts(book)[:2]
        target, why = _carried_book(
            book, books, accounts.get(book),
            [str(a) for b, a in accounts.items()
             if _book_parts(str(b))[:2] == lb])
        for cur, v in curs.items():
            cur = str(cur).upper()
            if not isinstance(v, dict) or not _finite(v.get("units")) \
                    or float(v["units"]) < 0:
                problems.append(_p(
                    "carry", f"{src}: early_out {book} {cur} carries {v!r} "
                    f"— units must be a finite number, not below zero; "
                    f"{repair}", y0, book, cur))
                continue
            units = float(v["units"])
            if target is None:
                problems.append(_p(
                    "carry", f"{src}: {M.shown(units, 2):,.2f} {cur} of {book} had "
                    f"already reached another of your accounts, and {why} "
                    f"— which of them sends them the record does not say; "
                    f"re-close {cy} with one book for it", y0, book, cur,
                    units))
                continue
            k = (target, cur)
            if k in opening and not opening[k].get("carried_from"):
                # The line gives the account's own units: the arrival's
                # are not in them or the departure is refused, as said.
                notes.append(f"{opening[k]['source']}: CASHOPEN for {target} "
                             f"{cur} replaces the prior year's carried "
                             f"balance, and with it the {M.shown(units, 2):,.2f} {cur} "
                             f"of its move out that had already arrived")
                continue
            if early_in is not None and units > _EPS:
                early_in[k] = units
    return carried, notes


def _in_lag(legs: List[Tuple[Any, ...]], dates: List[str]):
    """For each date of `dates` (ascending): (date, the legs of `legs`
    — (trade date, settle date, ...) — traded and not yet settled at
    its end, or settled and not yet traded). A sweep: the lags are a
    few days, so few legs are open at once."""
    order = sorted((leg for leg in legs if leg[0] != leg[1]),
                   key=lambda leg: min(leg[0], leg[1]))
    i, act = 0, []
    for d in dates:
        while i < len(order) and min(order[i][0], order[i][1]) <= d:
            act.append(order[i])
            i += 1
        act = [leg for leg in act if d < max(leg[0], leg[1])]
        yield d, act


def _on_trade_dates(points: List[List[Any]], net: List[List[Any]],
                    avgs: List[List[Any]],
                    legs: List[Tuple[str, str, float, Optional[float]]],
                    prev_end: str, y1: str) -> List[List[Any]]:
    """A book's [[date, units, cost]] of a foreign currency (the walk's,
    at the end of each SETTLEMENT day) on the TRADE-date basis, for a
    project whose tax_date is trade (tax-logic CA-RPT-20; backlog
    TJ-0627): at the end of each day, what had settled plus each leg
    traded and not yet settled (less one settled before its trade
    date). The walk of `tjs t1135` dates the securities on that
    basis: on settlement dates the cash that paid for shares was
    counted with them until it settled, and a sale's proceeds were in
    no row until then.

    A leg moves on its trade date: money coming in at its own cost (the
    cost per unit the walk gave it when it settled, else the pool's
    average), first repaying a debt (`net`: the settled units less a
    debt, the units held when positive); money going out at the average
    cost of what is then held. `avgs`: the pool's average cost per unit
    at the end of each day it changed; `legs`: (trade date, settle
    date, units signed, cost per unit or None)."""
    dates = {p[0] for p in points if prev_end <= p[0] <= y1}
    for td, sd, _a, _c in legs:
        if td == sd:
            continue
        dates.update(x for x in (td, sd) if prev_end < x <= y1)
        if min(td, sd) <= prev_end < max(td, sd):
            dates.add(prev_end)
    out: List[List[Any]] = []
    ip = in_ = ia = 0
    sp: Optional[List[Any]] = None
    sn: Optional[List[Any]] = None
    avg = 0.0
    for d, act in _in_lag(legs, sorted(dates)):
        while ip < len(points) and points[ip][0] <= d:
            sp = points[ip]
            ip += 1
        while in_ < len(net) and net[in_][0] <= d:
            sn = net[in_]
            in_ += 1
        while ia < len(avgs) and avgs[ia][0] <= d:
            avg = float(avgs[ia][1])
            ia += 1
        u = float(sn[1]) if sn else (float(sp[1]) if sp else 0.0)
        c = float(sp[2]) if sp and u > _EPS else 0.0
        outs: List[Tuple[float, Optional[float]]] = []
        for td, sd, amt, per in act:
            x = amt if td < sd else -amt
            own = per if amt > 0 else None
            if x > 0:
                rep = min(x, max(-u, 0.0))
                u += x
                c += (x - rep) * (own if own is not None else avg)
            else:
                outs.append((-x, own))
        for x, own in outs:
            take = min(x, max(u, 0.0))
            if own is None:
                own = c / u if u > _EPS else 0.0
            c -= take * own
            u -= x
        held = u if u > _EPS else 0.0
        pt = [d, M.units(held, 6), M.shown(max(c, 0.0), 2) if held else 0.0]
        if not out or out[-1][1:] != pt[1:]:
            out.append(pt)
    return out


def _trade_pool_cost(series: Dict[Tuple[str, str], List[List[Any]]],
                     fser: Dict[Tuple[str, str], List[List[Any]]],
                     favg: Dict[str, List[List[Any]]], prev_end: str
                     ) -> Dict[Tuple[str, str], List[List[Any]]]:
    """_on_trade_dates' [[date, units, cost]] of every book, their cost
    the trade-date POOL's average (one pool per currency across the
    accounts, s.47): on a day a leg traded and not yet settled moved
    units or cost in any book, the pool is the settled one (`favg`:
    [date, avg, units, cost]) plus what each book's trade-date point
    differs from its settled one (`fser`), and every book holds its
    units at that pool's average. Patched book by book, a sale's
    pending proceeds came in at their own cost in its account while the
    other accounts kept the settled average (backlog TJ-0720). Days with
    nothing in lag keep their points."""
    out = dict(series)
    for cur in sorted({k[1] for k in series}):
        ks = sorted(k for k in series if k[1] == cur)
        dates = sorted({p[0] for k in ks for p in series[k]
                        if p[0] >= prev_end})
        new: Dict[Tuple[str, str], List[List[Any]]] = {k: [] for k in ks}
        changed = False
        for d in dates:
            rows = {k: (float(t[1]), float(t[2])) if t else (0.0, 0.0)
                    for k, t in ((k, _point_on(series[k], d)) for k in ks)}
            lag = _lagged_pool(series, fser, favg, cur, d)
            if lag is not None:
                avg = lag[1] / lag[0] if lag[0] > _EPS else 0.0
                rows = {k: (u, M.shown(u * avg, 2) if u > _EPS else 0.0)
                        for k, (u, _c) in rows.items()}
                changed = True
            for k, (u, c) in rows.items():
                pt = [d, M.units(u, 6), c]
                if not new[k] or new[k][-1][1:] != pt[1:]:
                    new[k].append(pt)
        if changed:
            for k in ks:
                out[k] = new[k]
    return out


def _point_on(pts: List[List[Any]], d: str) -> Optional[List[Any]]:
    """The last of `pts` ([[date, ...], ...]) dated on or before `d`."""
    v = None
    for p in pts:
        if p[0] > d:
            break
        v = p
    return v


def _lagged_pool(series: Dict[Tuple[str, str], List[List[Any]]],
                 fser: Dict[Tuple[str, str], List[List[Any]]],
                 favg: Dict[str, List[List[Any]]], cur: str, d: str
                 ) -> Optional[Tuple[float, float]]:
    """(units, cost) of `cur`'s trade-date pool at the end of `d`
    (_trade_pool_cost), None on a day with nothing in lag."""
    du = dc = 0.0
    for k in sorted(k for k in series if k[1] == cur):
        t, st = _point_on(series[k], d), _point_on(fser.get(k, []), d)
        ut, ct = (float(t[1]), float(t[2])) if t else (0.0, 0.0)
        us, cs = (float(st[1]), float(st[2])) if st else (0.0, 0.0)
        du += ut - us
        dc += ct - cs
    if abs(du) <= _EPS and abs(dc) <= 0.005:
        return None
    pool = _point_on(favg.get(cur, []), d)
    pu = float(pool[2]) if pool and len(pool) > 3 else 0.0
    pc = float(pool[3]) if pool and len(pool) > 3 else 0.0
    return pu + du, pc + dc


def _trade_averages(series: Dict[Tuple[str, str], List[List[Any]]],
                    fser: Dict[Tuple[str, str], List[List[Any]]],
                    favg: Dict[str, List[List[Any]]], prev_end: str
                    ) -> Dict[str, List[List[Any]]]:
    """`favg` on trade dates: {currency: [[date, the pool's average cost per
    unit], ...]} at the end of each day it changed. What is in transit is
    costed by it as the books' units are (_trade_pool_cost): costed at the
    settled average, cash on its way missed another account's sale traded
    and not yet settled (backlog TJ-1129). Where that pool is empty (the
    move itself, traded and not yet settled, took the last of it), the
    average it had."""
    out: Dict[str, List[List[Any]]] = {}
    for cur, avgs in favg.items():
        days = {p[0] for p in avgs} | {
            p[0] for by in (series, fser) for k, pts in by.items()
            if k[1] == cur for p in pts if p[0] >= prev_end}
        for d in sorted(days):
            lag, at = _lagged_pool(series, fser, favg, cur, d), _point_on(avgs, d)
            if lag is not None and lag[0] <= _EPS and out.get(cur):
                continue
            avg = (lag[1] / lag[0] if lag is not None and lag[0] > _EPS
                   else float(at[1]) if at else 0.0)
            if not out.get(cur) or out[cur][-1][1] != avg:
                out.setdefault(cur, []).append([d, avg])
    return out


def _held_points(avgs: List[List[Any]], start: str, units: float,
                 end: str = "") -> List[List[Any]]:
    """[[date, units, cost], ...] of `units` in transit from `start` to the
    day before `end` (to the year's end without one): their cost at the end
    of each day, the pool's average cost per unit that day (`avgs`:
    [[date, average, ...], ...]; before its first day, that day's)."""
    def avg(d: str) -> float:
        at = _point_on(avgs, d) or (avgs[0] if avgs else None)
        return float(at[1]) if at else 0.0
    days = [start] + [p[0] for p in avgs
                      if start < p[0] and (not end or p[0] < end)]
    return [[d, M.units(units, 6), M.shown(units * avg(d), 2)] for d in days]


def _unwalked_cost(o: Dict[str, Any], cur: str, amt: float, base: str,
                   rate_of: RateOf) -> Optional[float]:
    """The cost per unit of `amt` units of `cur` coming in by `o`, an
    event the year's walk does not reach (traded in the year, settled
    after it): what it gives (a declared cost, the base amount a
    conversion paid, its value=), else the day's rate; None for a move
    between your own accounts (the pool's average) or no rate."""
    if amt <= _EPS:
        return None
    fee = float(o.get("fee") or 0.0)
    if o["kind"] == "flow" and o.get("cost") is not None:
        return float(o["cost"]) / amt
    if o["kind"] == "conv" and o.get("to_ccy") == cur:
        if o.get("from_ccy") == base:
            return (float(o["from_amt"]) + fee) / amt
        if o.get("value"):
            return (float(o["value"]) + fee) / amt
    if o["kind"] == "move":
        decl = o.get("decl") or {}
        if decl.get("how") == "own":
            return None
        if decl.get("how") == "cost" and decl.get("value") is not None:
            return float(decl["value"]) / amt
    for d in (o["sd"], o["td"]):
        r = rate_of(cur, d)
        if r is not None:
            return float(r)
    return None


def _base_holdings(ops: List[Dict[str, Any]], checks: List[Dict[str, Any]],
                   opening: Dict[str, Dict[str, Any]], lost: set,
                   year: int, basis: str = "settle"
                   ) -> List[Dict[str, Any]]:
    """Each book's balance of the base currency through `year`, for
    `tjs t1135` (tax-logic CA-RPT-20): [{"book", "ok", "why",
    "points": [[date, balance], ...]}] — the balance at the end of each
    day it changed, the first point the year's opening (dated the day
    before the year). A balance is given (`ok`) only where the books
    give it: an opening (a `CASHOPEN <Jan 1> <base>` line, else the
    statement's balance on or before the day before the year, the
    flows after it added) and every statement balance of the year
    reconciled within TOL, one on or after the year's last flow.
    `ops`: the base-currency flows ({"sd", "td", "time", "book",
    "amount"}), `checks` the statement balances (CASHBAL), `opening`
    {book: CASHOPEN line}, `lost` the account labels with flows no book
    could be told for. Else `why` says what is missing. `basis` "trade"
    gives the points on trade dates (a flow traded and not yet settled
    has moved: the trade-date balance, backlog TJ-0627); the checks are
    the same."""
    y0, y1 = f"{year}-01-01", f"{year}-12-31"
    prev_end = f"{year - 1}-12-31"
    books = sorted({o["book"] for o in ops} | {c["book"] for c in checks}
                   | set(opening))
    out: List[Dict[str, Any]] = []
    for book in books:
        mine = sorted((o for o in ops if o["book"] == book),
                      key=lambda o: (o["sd"], o["td"], o.get("time") or ""))
        stmts = sorted((c for c in checks if c["book"] == book),
                       key=lambda c: c["date"])

        def adj(d: str) -> float:
            # What a trade-date statement shows at the end of `d` beyond
            # the settled balance (as the foreign ledger's adj).
            a = 0.0
            for o in mine:
                if o["td"] <= d < o["sd"]:
                    a += o["amount"]
                elif o["sd"] <= d < o["td"]:
                    a -= o["amount"]
            return a

        row: Dict[str, Any] = {"book": book, "ok": False, "why": "",
                               "points": []}
        out.append(row)
        if book.split("/", 1)[0] in lost:
            row["why"] = ("rows in this currency of a .tt file whose book "
                          "cannot be told (add a CASHBOOK line)")
            continue
        if book in opening:
            bal = float(opening[book]["units"])
        else:
            before = [c for c in stmts if c["date"] <= prev_end]
            if not before:
                row["why"] = (f"no balance at the start of {year}: no "
                              f"statement balance on or before "
                              f"{prev_end} and no `CASHOPEN {y0}` line")
                continue
            last = before[-1]
            bal = float(last["balance"]) - adj(last["date"]) + sum(
                o["amount"] for o in mine
                if last["date"] < o["sd"] <= prev_end)
        pts: List[List[Any]] = [[prev_end, M.shown(bal, 2)]]
        for o in mine:
            if not y0 <= o["sd"] <= y1:
                continue
            bal += o["amount"]
            if pts[-1][0] == o["sd"]:
                pts[-1][1] = M.shown(bal, 2)
            else:
                pts.append([o["sd"], M.shown(bal, 2)])
        row["points"] = pts

        def bal_on(d: str) -> float:
            v = pts[0][1]
            for pd, pv in pts:
                if pd <= d:
                    v = pv
            return v
        bad = ""
        for c in stmts:
            if not prev_end <= c["date"] <= y1:
                continue
            led = bal_on(c["date"]) + adj(c["date"])
            if abs(float(c["balance"]) - led) > TOL:
                bad = (f"the statement balance at the end of {c['date']} "
                       f"is {M.shown(float(c['balance']), 2):,.2f}, the books' "
                       f"{M.shown(led, 2):,.2f} ({c.get('where') or 'CASHBAL'})")
                break
        active = [o["td"] for o in mine if y0 <= o["sd"] <= y1]
        if not bad and active:
            last_td = min(max(active), y1)
            if not any(last_td <= c["date"] <= y1 for c in stmts):
                bad = (f"no statement balance on or after its last {year} "
                       f"flow ({last_td}) to reconcile it against (a "
                       f"CASHBAL line)")
        row["ok"] = not bad
        row["why"] = bad
        if basis == "trade":
            row["points"] = _base_on_trade_dates(pts, mine, prev_end, y1)
    return out


def _base_on_trade_dates(pts: List[List[Any]], mine: List[Dict[str, Any]],
                         prev_end: str, y1: str) -> List[List[Any]]:
    """_base_holdings' settled [[date, balance]] on trade dates: the
    balance a trade-date statement shows at the end of each day (each
    flow traded and not yet settled added, one settled before its trade
    date taken back)."""
    legs = [(o["td"], o["sd"], float(o["amount"])) for o in mine]
    dates = {p[0] for p in pts}
    for td, sd, _a in legs:
        if td == sd:
            continue
        dates.update(x for x in (td, sd) if prev_end < x <= y1)
    out: List[List[Any]] = []
    ip, v = 0, 0.0
    for d, act in _in_lag(legs, sorted(dates)):
        while ip < len(pts) and pts[ip][0] <= d:
            v = float(pts[ip][1])
            ip += 1
        t = M.shown(v + sum(a if td < sd else -a for td, sd, a in act), 2)
        if not out or out[-1][1] != t:
            out.append([d, t])
    return out


def _refund_legs(row: Dict[str, Any], legs: List[Tuple]) -> List[Tuple]:
    """`legs` ([(currency, amount, cost, (sd, td, time))]) of a trade
    with commission refunds folded into its cost (`commission_refunds`,
    "<date> <cash>; ..." in the trade's currency: IB's Commission
    Adjustments): the trade's own leg less the refunds (the commission
    it paid in full, on its date) and a leg per refund on its own date.
    Read at the folded net, the cash of a refund was walked months
    early, at the trade date's rate (backlog TJ-0748). Unchanged for a
    row without refunds, or no leg in its currency."""
    raw = str(row.get("commission_refunds") or "").strip()
    cur = str(row.get("currency") or "").upper()
    if not raw or not any(str(c or "").upper() == cur for c, *_ in legs):
        return legs
    refunds: List[Tuple[str, float]] = [
        (r.date, float(r.amount)) for r in parse_commission_refunds(raw)]
    if not refunds:
        return legs
    total = sum(a for _d, a in refunds)
    out = [(c, a - total if str(c or "").upper() == cur else a, k, w)
           for c, a, k, w in legs]
    return out + [(cur, a, None, (d, d, "")) for d, a in refunds]


def _assumed_key(row: Dict[str, Any]) -> int:
    """The walk's key of a books row whose gross and tax were inferred at
    an assumed withholding rate (lib/assumed_withholding), 0 for any
    other: the row itself (`id`), which _Evidence joins to its payment,
    so a row with no id field joins as well (backlog TJ-6178)."""
    from taxjson.lib.assumed_withholding import is_assumed
    return id(row) if is_assumed(row) else 0


def _event_mark(o: Dict[str, Any]) -> Dict[str, Any]:
    """The mark an event of the op `o` carries, as its books row does
    (lib/assumed_withholding `event_mark`), with the row's key under
    `_assumed` (_assumed_withholding reads it and takes it out)."""
    if not o.get("assumed"):
        return {}
    from taxjson.model.transaction import WITHHOLDING_ASSUMED
    return {"withholding_basis": WITHHOLDING_ASSUMED, "_assumed": o["assumed"]}


def _zero_tax_receipts(native: List[Dict[str, Any]],
                       legs: Dict[int, Dict[str, Any]]) -> Dict[int, int]:
    """{the walk's key of a gross leg: its TAX leg's} for each marked TAX
    leg whose tax rounds to zero (backlog TJ-6178): it moves no cash, its
    payment's gross does (a receipt; a reversal's disposal), so _Evidence
    walks that gross leg as the payment. The income views' own pairing
    names it (lib/assumed_withholding `payments`, by the rows' ids; a row
    without an id, or sharing one, is not named)."""
    from taxjson.lib import assumed_withholding as AW
    if not any(abs(t.get("net_amount") or 0.0) < _EPS for t in legs.values()):
        return {}
    ids: Dict[str, List[Dict[str, Any]]] = {}
    for r in native:
        if r.get("id") and AW.is_assumed(r):
            ids.setdefault(str(r["id"]), []).append(r)
    out: Dict[int, int] = {}
    for pay in AW.payments(native):
        t, d = ids.get(pay["tax_id"]) or [], ids.get(pay["id"]) or []
        if len(t) == len(d) == 1 and id(t[0]) in legs and abs(
                t[0].get("net_amount") or 0.0) < _EPS:
            out[id(d[0])] = id(t[0])
    return out


def _assumed_close_problem(close: Any) -> Optional[str]:
    """What is wrong with a close's `assumed_withholding` (backlog
    TJ-6178), else None, for both its readers: `close_problem` (`tjs
    check-filed`, every reader of the lock) and the next year's carry
    (_Evidence). No key: a close written before the list (none). Any
    present value is checked whole: a list of payments
    (lib/assumed_withholding `payment_problem`), each resting on what the
    close holds: `pool`, units of its currency in a book or in transit;
    `debt`, its book owing that currency."""
    if not isinstance(close, dict) or "assumed_withholding" not in close:
        return None
    from taxjson.lib.assumed_withholding import payment_problem
    v = close["assumed_withholding"]
    if not isinstance(v, list):
        return f"assumed_withholding is {v!r}, not a list of payments"
    books = close.get("books") if isinstance(close.get("books"), dict) else {}

    def units(table: Any, cur: str) -> float:
        x = table.get(cur) if isinstance(table, dict) else None
        return float(x["units"]) if isinstance(x, dict) and _finite(x.get("units")) else 0.0
    held = {str(c).upper() for t in list(books.values()) + [close.get("transit")]
            if isinstance(t, dict) for c in t if units(t, c) > _EPS}
    for i, e in enumerate(v):
        bad = payment_problem(e)
        if bad:
            return f"assumed_withholding[{i}] {bad}"
        cur = e["currency"].upper()
        if e["pool"] and cur not in held:
            return (f"assumed_withholding[{i}] rests on the {cur} units, and the "
                    f"close holds none")
        if e["debt"] and not units(books.get(e["book"]), cur) < -_EPS:
            return (f"assumed_withholding[{i}] rests on {e['book']}'s {cur} debt, and "
                    f"the close records none")
    return None


class _Evidence:
    """build's record of the marked TAX legs, whose tax the books inferred
    at an assumed withholding rate (lib/assumed_withholding), and of what
    of the year's cash they moved (backlog TJ-6178).

    Each leg is one payment, found by the row itself (the op's `assumed`,
    `_assumed_key`): never joined to its dividend row, so a leg needs no
    partner and none is refused; a leg whose tax rounds to zero, which
    moves no cash, is walked as its payment's gross leg (`alias`,
    `_zero_tax_receipts`). After each op the walk takes (`after`): a TAX
    leg that changed a pool (`pool`, a currency's units and their cost,
    in transit too) or a debt (`owed`, a book's in a currency) adds its
    key to that pool's or that debt's set; a disposal from a pool, or a
    debt repaid (fewer units), puts what the set holds in `in_gain` (the
    year's gain rests on it; a leg's own spend too), and a kept
    withdrawal, which only takes cost out, does not; a pool that has
    reached zero units, or a debt repaid, empties its set. The prior year's close seeds
    them (`carry`'s list, checked whole first: `_assumed_close_problem`):
    a payment on the units where an opening took units of its currency
    from the close (a book's, above zero, or in transit); on a debt, where
    the book that owed it opens owing it again (a CASHOPEN line in its
    place, or a zero row, takes nothing). Each opening so taken is marked
    (`marks`); `took[j]`: what of the opening the carried payment j rests
    on (`pool`, `debt`, `transit`) and, for a debt, the book that opens
    owing it (`book`: the opening's, the account's book this year)."""

    def __init__(self, native: List[Dict[str, Any]], pool: Dict[str, List[float]],
                 owed: Dict[Tuple[str, str], List[float]],
                 opening: Dict[Tuple[str, str], Dict[str, Any]],
                 transit_in: Dict[str, Dict[str, float]], carry: Optional[Dict[str, Any]],
                 problems: List[Dict[str, Any]], year: int) -> None:
        from taxjson.lib import assumed_withholding as AW
        self.native, self.pool, self.owed = native, pool, owed
        self.legs = {id(r): r for r in native if AW.is_tax_leg(r)}
        self.alias = _zero_tax_receipts(native, self.legs)
        # {leg key: the book its op walked}, in the walk's order; ("pool",
        # cur) or ("debt", book, cur) -> {("p", leg key) | ("c", carried j)}.
        self.walked: Dict[int, str] = {}
        self.sets: Dict[Tuple[str, ...], set] = {}
        self.in_gain: set = set()
        self.carried: List[Dict[str, Any]] = []
        self.took: List[Dict[str, Any]] = []
        self.marks: set = set()
        self._was = self._state()
        if not carry or carry.get("problem") or "assumed_withholding" not in carry:
            return
        bad = _assumed_close_problem(carry)
        if bad:
            cy = carry.get("year")
            rec = carry.get("record") or f"filed/{cy}.json"
            problems.append(_p("carry", f"close of {cy}: its {bad} — the prior-year record "
                               f"is damaged: restore {rec} from git or re-close {cy} with "
                               f"this ledger", f"{year}-01-01"))
            return
        for e in carry["assumed_withholding"]:
            cur, j = e["currency"].upper(), ("c", len(self.carried))
            mine = [k for k, o in opening.items() if e["pool"] and o.get("carried_from")
                    and k[1] == cur and float(o["units"]) > _EPS]
            moving = bool(e["pool"]) and float(
                (transit_in or {}).get(cur, {}).get("units", 0.0)) > _EPS
            owing = [k for k, o in opening.items() if e["debt"] and k[1] == cur
                     and o.get("carried_from") == e["book"] and float(o["units"]) < -_EPS]
            if mine or moving:
                self.sets.setdefault(("pool", cur), set()).add(j)
            for k in owing:
                self.sets.setdefault(("debt",) + k, set()).add(j)
            if mine or moving or owing:
                self.marks.update(mine + owing)
                self.carried.append(e)
                self.took.append({"pool": bool(mine or moving), "debt": bool(owing),
                                  "transit": moving, "book": owing[0][0] if owing else ""})

    def _state(self) -> Tuple[Dict[str, Tuple[float, float]],
                              Dict[Tuple[str, str], Tuple[float, float]]]:
        return ({c: (p[0], p[1]) for c, p in self.pool.items()},
                {k: (d[0], d[1]) for k, d in self.owed.items()})

    def spent(self, cur: str) -> None:
        """Units of `cur` leave the pool for a debt in an op that brings as
        many in or more (build's `brought`): `after` sees no fewer units, and
        the gain rests on what the pool held before it all the same."""
        self.in_gain |= self.sets.get(("pool", cur), set())

    def after(self, o: Dict[str, Any], record_op: Callable[[Dict[str, Any]], None]) -> None:
        """The walk's step after op `o` (build's `record_op` first)."""
        record_op(o)
        now = self._state()
        rid = o.get("assumed") or 0
        rid = self.alias.get(rid, rid)
        mine = rid in self.legs
        if mine:
            self.walked.setdefault(rid, o["book"])
        # A kept withdrawal (declared, or an undeclared one's reading)
        # takes units out at their cost: no disposal, no gain on them.
        kept = (o.get("kind") == "move" and (o.get("amount") or 0.0) < 0
                and (o.get("decl") or {"how": "kept"}).get("how") == "kept")
        for pos, (n, w) in enumerate(zip(now, self._was)):
            for k in set(n) | set(w):
                if n.get(k) == w.get(k):
                    continue
                name = ("pool", k) if pos == 0 else ("debt",) + tuple(k)
                # Fewer units: a disposal from the pool, a debt repaid —
                # a gain, resting on what the set held before it (and on
                # the leg itself, its own spend).
                if n.get(k, (0.0, 0.0))[0] < w.get(k, (0.0, 0.0))[0] - _EPS and (
                        pos or not kept):
                    self.in_gain |= self.sets.get(name, set()) | ({("p", rid)} if mine else set())
                if mine:
                    self.sets.setdefault(name, set()).add(("p", rid))
        for name in list(self.sets):
            left = (now[0].get(name[1]) if name[0] == "pool" else now[1].get(name[1:]))
            if left is None or left[0] <= _EPS:
                del self.sets[name]
        self._was = now


def _assumed_withholding(doc: Dict[str, Any], ev: _Evidence,
                         income_rules: Any = None) -> Dict[str, Any]:
    """`doc` (build's) with the marked TAX legs its figures rest on
    (lib/assumed_withholding; backlog TJ-6178): their tax, inferred at an
    assumed rate, was spent from the cash or came back, so the year's FX
    gain and the cost the close carries follow from the rate. Nothing it
    computed moves.

    `assumed_withholding` (always a list, FX_KEYS): the payments the prior
    year's close carried (`opening` true; _Evidence; one on a debt named
    by the book that opens owing it), then each TAX leg the year walked,
    as its row gives it (`tax_entry`; one whose tax rounds to zero too,
    walked as its payment's gross), dated as the income views date it
    (`income_rules`: their own `payments`' dates where its id names it,
    a trust's record date its dividend leg gives among them, else
    IncomeRules `withholding_dates` over the account's whole books, as
    `tjs divs-sum` does; the day its cash moved without them), `fx_gain`
    the gain of its own spend (null where no tax was spent), `id` its
    row's (where the books give none, or two legs share one, its export
    and its place among that export's marked TAX legs: `rbc.csv #2`).
    The close lists them (`close.assumed_withholding`,
    CLOSE_KEYS, only when there is one) while its pool or debt still holds
    them, and only where the ledger computed: `tjs close-year` records
    no other close. Each opening taken from such a close is marked
    `assumed_withholding` true."""
    from taxjson.lib import assumed_withholding as AW
    gains: Dict[int, List[float]] = {}
    for e in doc["events"]:
        rid = e.pop("_assumed", None)
        if rid:
            gains.setdefault(rid, []).append(e["gain"])
    # (Its keys name the account: all the books at once, as per account.)
    wh = income_rules.withholding_dates(ev.native) if income_rules is not None else {}
    seen: Dict[str, int] = {}
    for t in ev.legs.values():
        seen[str(t.get("id") or "")] = seen.get(str(t.get("id") or ""), 0) + 1
    dated = {p["tax_id"]: (p["income_date"], p["tax_date"]) for p in (AW.payments(
        ev.native, income_date=income_rules.income_date, tax_date=lambda r: wh.get(id(r)))
        if income_rules is not None else []) if p["tax_id"] and seen.get(p["tax_id"]) == 1}
    ref: Dict[int, str] = {}
    at_src: Dict[str, int] = {}
    for rid, t in ev.legs.items():
        src = str(t.get("source") or "")
        at_src[src] = at_src.get(src, 0) + 1
        i = str(t.get("id") or "")
        ref[rid] = i if i and seen[i] == 1 else f"{src or '-'} #{at_src[src]}"
    # Carried on while the close records what it rests on (the check its
    # list is held to: _assumed_close_problem).
    close, kept = doc["close"], {}
    rec = [(b, c, float(v["units"])) for b, curs in close["books"].items()
           for c, v in curs.items()]
    moving = {c for c, v in (close.get("transit") or {}).items() if float(v["units"]) > _EPS}
    held = {c for _b, c, u in rec if u > _EPS} | moving
    owing = {(b, c) for b, c, u in rec if u < -_EPS}
    for name, keys in sorted(ev.sets.items()) if doc["status"] == "computed" else ():
        on = name[0] == "pool" and name[1] in held or name[0] == "debt" and name[1:] in owing
        for k in keys if on else ():
            flags = kept.setdefault(k, {"pool": False, "debt": False, "transit": False})
            flags[name[0]] = True
            if name[0] == "pool":
                flags["transit"] = name[1] in moving
            else:
                flags["book"] = name[1]
    out: List[Dict[str, Any]] = []
    closing: List[Dict[str, Any]] = []

    def put(base: Dict[str, Any], k: Tuple[str, int], fx_gain: Optional[float],
            took: Optional[Dict[str, bool]]) -> None:
        f = kept.get(k)
        at = took if took is not None else (f or {})
        out.append(dict(base, fx_gain=fx_gain, in_gain=k in ev.in_gain,
                        opening=took is not None, closing=f is not None,
                        **{x: bool(at.get(x)) for x in ("pool", "debt", "transit")}))
        if f is not None:
            closing.append(dict(base, pool=f["pool"], debt=f["debt"],
                                book=f.get("book", base["book"])))
    for j, e in enumerate(ev.carried):
        put(dict({x: e[x] for x in AW.TAX_KEYS}, book=ev.took[j]["book"] or e["book"]),
            ("c", j), None, ev.took[j])
    # A zero tax the walk never met (its gross not named): the row's book.
    zero = [(rid, t["_book"]) for rid, t in ev.legs.items() if rid not in ev.walked
            and abs(t.get("net_amount") or 0.0) < _EPS and t.get("_book")
            and str(t.get("currency") or "").upper() != doc["currency"]
            and str(t.get("date_settle") or t.get("date") or "")[:4] == str(doc["year"])]
    for rid, book in list(ev.walked.items()) + zero:
        t = ev.legs[rid]
        when = wh.get(id(t)) or (income_rules.income_date(t) if income_rules else "")
        idate, tdate = dated.get(str(t.get("id") or ""), (when, when))
        spent = gains.get(rid)
        put(dict(AW.tax_entry(t, book=book, income_date=idate, tax_date=tdate), id=ref[rid]),
            ("p", rid), M.shown(math.fsum(spent), 2) + 0.0 if spent else None, None)
    for k in sorted(ev.marks):
        doc["opening"][f"{k[0]} {k[1]}"]["assumed_withholding"] = True
    if closing:
        close["assumed_withholding"] = closing
    doc["assumed_withholding"] = out
    return doc


def _brought(pool, owed, evid, stat, arrive, in_cost, o, cur: str, x: float,
             cost: float) -> None:
    """The walk's step (`build`) for units held outside the books that come
    in at their declared cost (`cost=`): they join the pool at it, and then
    only change place, as an own move's do (`arrive`): a debt of the account
    is repaid with currency you held, disposed of at the day's value, the
    debt settled at it. Their cost stood in for that value: one gain on the
    debt, none on the currency, with no rate asked for (TJ-6524). (A credit
    with no declaration is walked at no cost for `stated` alone, by `inflow`:
    no currency of yours known to be spent, TJ-6521.)"""
    if x <= _EPS:
        return                  # no units: nothing acquired (TJ-0722)
    if in_cost is not None:
        in_cost[(o.get("seq"), cur)] = cost / x
    stat(cur)["acquired"] += x
    if (owed.get((o["book"], cur)) or [0.0])[0] > _EPS:
        evid.spent(cur)
    p = pool.setdefault(cur, [0.0, 0.0])
    p[0] += x
    p[1] += cost
    arrive(o, cur, x)


def build(native: List[Dict[str, Any]], cash: Dict[str, Any], base: str,
          year: int, rate_of: RateOf, *, country: str,
          carry: Optional[Dict[str, Any]] = None,
          inflow_spot: bool = False,
          holdings: bool = False,
          holdings_basis: str = "settle", income_rules: Any = None,
          _unstated_at_nil: bool = False) -> Dict[str, Any]:
    """The v2 ledger of `year`. `native`: the taxable accounts' native
    rows, each with `_book` (lib/cash_events.Books.for_file; None when
    no book can be told). `cash`: lib/cash_events.collect's result.
    `carry`: the prior year's close ({"year", "currency", "books": {book:
    {cur: {"units", "cost"}}}, "accounts": {book: hashed account}}; a
    "problem" text when the record exists but could not be read:
    pipeline/run._fx_cash_carry) — checked, never trusted
    (_carry_openings). `inflow_spot`: [settings] fx_cash_inflow_cost
    = "spot" (an undeclared inflow costs the day's rate). `income_rules`: _assumed_withholding's.

    `holdings` (`tjs t1135`, tax-logic CA-RPT-20) adds the doc's
    `holdings`: {"foreign": [{"book", "currency", "points": [[date,
    units, cost], ...]}] — each book's units of each foreign currency
    at the end of each day they or the pool's average cost changed,
    their cost the units times the pool's average cost per unit (one
    pool per currency, s.47), the first point the year's opening dated
    the day before it; "base": _base_holdings' balances of the base
    currency; "transit": the own moves in transit at the close, which
    no book's units hold (_transit_where; backlog TJ-0946);
    "transit_spans": those that arrived in the year (_transit_spans;
    backlog TJ-1129); "currencies":
    each [book, currency] with an opening or an event of the year;
    "interest": the year's INTEREST rows naming no symbol,
    [{"id", "date", "account", "currency"}] — the currency it was paid
    in (a USD stablecoin's as USD where they are cash), which the base
    books do not keep: the income of that cash row (backlog TJ-0628)}.
    Where the walk went on past a refused inflow at the day's rate (no cost
    declared, or an own move that left nowhere), "stated" is the `holdings`
    with those inflows at no cost (`_unstated_at_nil`): what the cash cost
    at least, on what the books state (t1135_cash.cash_doc; TJ-6521).
    `holdings_basis` is the project's tax_date: "settle" (the
    walk's own dates) or "trade" (each leg traded and not yet settled
    has moved: _on_trade_dates; backlog TJ-0627) — the dates `tjs
    t1135` walks the securities on, so the cash that paid for shares is
    never counted with them, nor a sale's proceeds left out."""
    from taxjson.lib.cash_legs import _cash_leg_dates, _reward_cash
    if holdings_basis not in ("settle", "trade"):
        raise ValueError(f"holdings_basis {holdings_basis!r}: settle or "
                         f"trade")
    trade_basis = holdings and holdings_basis == "trade"
    base = base.upper()
    y0, y1 = f"{year}-01-01", f"{year}-12-31"
    prev_end = f"{year - 1}-12-31"
    problems: List[Dict[str, Any]] = [
        _p("input", t) for t in cash.get("problems") or []]
    notes: List[str] = []
    # The base currency's flows, statement balances and openings, for
    # `holdings` (_base_holdings); the labels with flows of it no book
    # could be told for.
    base_ops: List[Dict[str, Any]] = []
    base_checks: List[Dict[str, Any]] = []
    base_open: Dict[str, Dict[str, Any]] = {}
    base_lost: set = set()

    def in_year(d: str) -> bool:
        return y0 <= d <= y1

    # ------------------------------------------------ the unit-moving ops
    ops: List[Dict[str, Any]] = []
    seq = [0]

    def op(**kw) -> None:
        seq[0] += 1
        kw.setdefault("time", "")
        kw["seq"] = seq[0]
        ops.append(kw)

    from taxjson.lib.futures import (has_plain_futures, method_for,
                                     settle_futures_dicts)
    if has_plain_futures(native):
        native = settle_futures_dicts(list(native), method_for(country),
                                      fee_basis=True)
    unattributed: Dict[str, int] = {}
    # A statement's period: a row it carries dated before the period (a
    # correction IB posts with the original date) moved its cash inside
    # the period — the statement's own balances say so.
    import re as _re
    period_start: Dict[Tuple[str, str], str] = {}
    for ev in cash.get("events") or []:
        if ev.get("kind") == "PERIOD":
            period_start[(ev.get("label", ""), ev.get("file", ""))] = \
                ev["start"]
    redated = 0
    # The stablecoin policy of the project (lib/cash_events.collect): a
    # US project's stablecoin is property, so a reward in one priced in
    # a foreign currency moves none of it (backlog TJ-0493).
    stable_cash = cash.get("stablecoins_as_cash")
    if stable_cash is None:
        from taxjson.lib.country import stablecoin_model
        stable_cash = stablecoin_model(country) == "cash"
    stable_cash = bool(stable_cash)
    # `holdings`: the year's interest rows naming no symbol (interest an
    # account pays on its cash), each with the currency it was paid in:
    # the base books carry it in the base currency only, and `tjs
    # t1135` makes it the income of that currency's cash row (tax-logic
    # CA-RPT-14; backlog TJ-0628).
    interest: List[Dict[str, Any]] = []
    for row in native:
        sd = str(row.get("date_settle") or row.get("date") or "")[:10]
        td = str(row.get("date") or sd)[:10]
        if holdings and str(row.get("action") or "").upper() == "INTEREST" \
                and str(row.get("symbol") or "").upper() in ("", "CASH") \
                and row.get("id") and td[:4] == str(year):
            from taxjson.lib.brokerages._crypto_common import \
                USD_STABLECOINS
            icur = str(row.get("currency") or "").upper()
            if stable_cash and icur in USD_STABLECOINS:
                icur = "USD"
            interest.append({"id": str(row["id"]), "date": td,
                             "account": str(row.get("account") or ""),
                             "currency": icur})
        ps = period_start.get((str(row.get("account") or ""), _re.sub(
            r"#\d+$", "", str(row.get("source") or ""))))
        if ps and td < ps:
            td, sd = ps, max(sd, ps)
            redated += 1
        when = (sd, td, str(row.get("time") or ""))
        # A corporate action's cash paid after its row's date: on the
        # day it came (backlog TJ-1063, TJ-1106).
        legs = [(c, a, None, (paid, paid, when[2]) if paid > sd else when)
                for c, a, paid in _cash_leg_dates(row, stable_cash)]
        rw = _reward_cash(row, stable_cash)
        if rw is not None:
            # The reward's own currency comes in, at the value the
            # income is booked at when that is in the base currency
            # (else at the day's rate, as a reward priced in it).
            v = float(row.get("gross_amount") or row.get("net_amount")
                      or 0.0)
            legs = [(rw[0], rw[1], abs(v) if str(row.get("currency")
                                                 or "").upper() == base
                     else None, when)]
        else:
            legs = _refund_legs(row, legs)
        for cur, amt, cost, (sd, td, tm) in legs:
            cur = (cur or "").upper()
            if not cur or abs(amt) < _EPS:
                continue
            book = row.get("_book")
            if cur == base:
                if not holdings:
                    continue
                if book is None:
                    if in_year(sd) or (td < y0 <= sd):
                        base_lost.add(str(row.get("account") or ""))
                    continue
                base_ops.append({"sd": sd, "td": td, "book": book,
                                 "time": tm, "amount": float(amt)})
                continue
            if book is None:
                if in_year(sd) or (td < y0 <= sd):
                    src = str(row.get("source") or "?")
                    unattributed[f"{row.get('account')}/{src}"] = \
                        unattributed.get(f"{row.get('account')}/{src}",
                                         0) + 1
                continue
            op(kind="flow", sd=sd, td=td, time=tm,
               clockless=str(row.get("action") or "").upper()
               in _NO_CLOCK_ACTIONS,
               book=book, currency=cur, amount=float(amt), cost=cost, assumed=_assumed_key(row),
               desc=f"{row.get('action')} {row.get('symbol') or ''}"
                    .strip(), where=str(row.get("source") or ""))
    if redated:
        notes.append(f"{redated} row(s) of a statement dated before its "
                     f"period (a correction posted with the original "
                     f"date) moved their cash inside the period: walked "
                     f"at the period's first day")
    for where, n in sorted(unattributed.items()):
        problems.append(_p(
            "book", f"{where}: {n} cash leg(s) in a foreign currency in or "
            f"across {year}, and the account folder holds several broker "
            f"accounts — add a `CASHBOOK <book>` line to the file (split "
            f"it when its rows are several accounts')"))

    events = list(cash.get("events") or [])
    lines = list(cash.get("lines") or [])
    checks: List[Dict[str, Any]] = []
    for ev in events:
        # (IB's Forex Balances cross-check: the base currency's line is
        # not a foreign-cash balance.)
        if ev["kind"] == "NOTE" and str(ev.get("currency") or "").upper() \
                != base:
            notes.append(ev["text"])
    # .tt CASHMOVE lines: a declaration of a broker's move when one
    # matches, else a move of their own; a stablecoin send's saved
    # decision where none does (`_declarations`; `tjs cash` lists the same).
    decl_warnings = _declarations(events, lines, base, year, problems, carry)
    # A conversion's commission in the base currency (IB's "Comm in
    # CAD", a Kraken conversion fee in CAD): part of the base amount
    # actually paid or received (CA-FX-07; a purchase commission adds
    # to the cost, CA-ACB-02), never a cash flow of its own — dropped
    # with the base currency's other flows, it left the currency bought
    # that much too cheap (backlog TJ-0456). Keyed by the conversion's
    # book and row (`_fee_of`, the broker's parse).
    conv_fee: Dict[Tuple[str, str], float] = {}
    # A commission in the currency the conversion sells or buys (a
    # Kraken fee of 10 USD on USD sold for CAD): the units it took are
    # part of what was disposed of for the amount received, or come off
    # the units the amount paid bought (CA-FX-07). Walked as a spend of
    # its own at the day's rate, it made a gain of its own and left the
    # conversion's short by its units (backlog TJ-0621). Keyed as
    # conv_fee; {currency: units}.
    conv_ccys: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for ev in events:
        if ev["kind"] == "FXCONV" and ev.get("book") \
                and ev.get("origin") != "tt":
            conv_ccys[(ev["book"], str(ev.get("where") or ""))] = (
                str(ev["from_ccy"]).upper(), str(ev["to_ccy"]).upper())
    side_fee: Dict[Tuple[str, str], Dict[str, float]] = {}
    folded: set = set()
    for ev in events:
        if ev["kind"] == "FLOW" and ev.get("_fee_of") and ev.get("book"):
            k = (ev["book"], str(ev["_fee_of"]))
            cur = ev["currency"].upper()
            if cur == base:
                conv_fee[k] = conv_fee.get(k, 0.0) - float(ev["amount"])
            elif cur in conv_ccys.get(k, ()):
                fees = side_fee.setdefault(k, {})
                fees[cur] = fees.get(cur, 0.0) - float(ev["amount"])
                folded.add(id(ev))
    for ev in events + [x for x in lines if not x.get("matched")]:
        if id(ev) in folded:
            continue            # in its conversion (side_fee)
        kind = ev["kind"]
        book = ev.get("book")
        if kind in ("FXCONV", "CASHMOVE", "CASHBAL", "FLOW",
                    "CASHOPEN") and not book:
            # A CASHOPEN of a foreign currency with no book is reported
            # too, not dropped by the openings below (2026-10 audit #52).
            if ev.get("origin") == "tt" and (
                    kind == "CASHBAL" or in_year(ev["date"])) and not (
                    kind == "CASHOPEN"
                    and str(ev.get("currency", "")).upper() == base):
                problems.append({**_p(
                    "book", f"{ev.get('where')}: "
                    f"{ev.get('book_problem') or 'no book'}",
                    ev["date"], "", ev.get("currency", "")),
                    # The account whose file holds it: its cash, not its
                    # book, is what cannot be walked (t1135_cash.cash_doc;
                    # backlog TJ-1174).
                    "account": str(ev.get("label") or "")})
            if holdings and kind != "CASHOPEN" and base in (
                    str(ev.get(k) or "").upper()
                    for k in ("currency", "from_ccy", "to_ccy")) \
                    and (kind == "CASHBAL" or in_year(ev["date"])):
                base_lost.add(str(ev.get("label") or ""))
            continue
        if kind == "FXCONV":
            ck = (book, str(ev.get("where") or ""))
            broker = ev.get("origin") != "tt"
            fee = conv_fee.pop(ck, 0.0) if broker else 0.0
            sides = side_fee.pop(ck, {}) if broker else {}
            fc_, tc_ = ev["from_ccy"].upper(), ev["to_ccy"].upper()
            # The broker's clock when it gives one (IB's Forex rows): one
            # day's conversions walked in the order they were executed,
            # not the order of the rows (backlog TJ-0859).
            op(kind="conv", sd=ev["settle"], td=ev["date"], book=book,
               time=str(ev.get("time") or ""),
               from_ccy=fc_,
               from_amt=float(ev["from_amt"]) + sides.get(fc_, 0.0),
               to_ccy=tc_,
               to_amt=float(ev["to_amt"]) - sides.get(tc_, 0.0),
               value=ev.get("value"), desc=ev.get("desc") or "FXCONV",
               where=ev.get("line_where") or ev.get("where", ""),
               fee=fee)
            if holdings and base in (fc_, tc_):
                base_ops.append({
                    "sd": ev["settle"], "td": ev["date"], "book": book,
                    "time": str(ev.get("time") or ""),
                    "amount": (float(ev["to_amt"]) if tc_ == base
                               else -float(ev["from_amt"]))})
        elif kind == "FLOW":
            if ev["currency"].upper() != base:
                op(kind="flow", sd=ev["settle"], td=ev["date"], book=book,
                   time=str(ev.get("time") or ""),
                   currency=ev["currency"].upper(), amount=ev["amount"],
                   desc=ev.get("desc", ""), where=ev.get("where", ""))
            elif holdings:
                base_ops.append({"sd": ev["settle"], "td": ev["date"],
                                 "book": book,
                                 "time": str(ev.get("time") or ""),
                                 "amount": float(ev["amount"])})
        elif kind == "CASHMOVE":
            if ev["currency"].upper() != base:
                op(kind="move", sd=ev["settle"], td=ev["date"], book=book,
                   currency=ev["currency"].upper(), amount=ev["amount"],
                   decl=ev.get("decl"), desc=ev.get("desc", ""),
                   send_unclear=ev.get("send_unclear"),
                   row_needed=ev.get("row_needed"),
                   where=(ev.get("line_where") or ev.get("where", "")),
                   decl_where=ev.get("decl_where") or (
                       ev.get("where") if ev.get("origin") == "tt"
                       else ""))
            elif holdings:
                base_ops.append({"sd": ev["settle"], "td": ev["date"],
                                 "book": book,
                                 "own": (ev.get("decl") or {}).get("how")
                                 == "own",
                                 "amount": float(ev["amount"])})
        elif kind == "CASHBAL":
            if ev["currency"].upper() != base:
                checks.append(dict(ev, currency=ev["currency"].upper()))
            elif holdings:
                base_checks.append(ev)

    # ------------------------------------------------ openings
    opening: Dict[Tuple[str, str], Dict[str, Any]] = {}
    base_seen: Dict[str, Dict[str, Any]] = {}
    base_bad: Dict[str, str] = {}
    for ln in [x for x in lines if x["kind"] == "CASHOPEN"]:
        cur = ln["currency"].upper()
        if cur == base:
            # The base currency's balance at the start of the year
            # (_base_holdings): no cost of its own to carry. A second
            # line for the book is refused as a foreign currency's is:
            # the first was taken, so the order of the lines chose the
            # T1135 cash cost (backlog TJ-0840).
            if ln["date"] != y0 or not ln.get("book"):
                continue
            first = base_seen.get(ln["book"])
            if first is not None:
                text = (f"{ln.get('where')}: a second CASHOPEN for "
                        f"{ln['book']} {cur} (the first: "
                        f"{first.get('where')}) — keep one")
                problems.append(_p("opening", text, y0, ln["book"], cur))
                base_bad.setdefault(ln["book"], text)
                continue
            base_seen[ln["book"]] = ln
            if holdings:
                base_open[ln["book"]] = ln
            continue
        if ln["date"] != y0:
            if in_year(ln["date"]):
                problems.append(_p(
                    "opening", f"{ln.get('where')}: CASHOPEN is the "
                    f"settled balance at the start of the year — date it "
                    f"{y0}", ln["date"], ln.get("book") or "", cur))
            continue
        if not ln.get("book"):
            continue            # already a book problem above
        k = (ln["book"], cur)
        if k in opening:
            problems.append(_p("opening", f"{ln.get('where')}: a second "
                               f"CASHOPEN for {ln['book']} {cur} — keep "
                               f"one", y0, ln["book"], cur))
            continue
        opening[k] = {"units": ln["units"], "cost": ln["cost"],
                      "source": ln.get("where") or "CASHOPEN"}
    carried = 0
    # Own moves the prior year's close left in transit (TJ-0656):
    # {currency: {"units", "cost"}}, into the pool and `transit`.
    transit_in: Dict[str, Dict[str, float]] = {}
    # An own move's arrival the prior year walked, its departure settling
    # this year (TJ-1076): {(book, currency): units}.
    early_in: Dict[Tuple[str, str], float] = {}
    if carry:
        carried, _cn = _carry_openings(carry, opening, cash.get("books"),
                                       base, year, problems, transit_in,
                                       early_in)
        notes.extend(_cn)

    # Trade-date vs settle-date: what a statement shows at the end of D
    # beyond the settled ledger.
    def _legs(o: Dict[str, Any]) -> List[Tuple[str, float]]:
        if o["kind"] == "conv":
            return [(o["from_ccy"], -o["from_amt"]),
                    (o["to_ccy"], o["to_amt"])]
        return [(o["currency"], o["amount"])]

    by_bc: Dict[Tuple[str, str], List[Tuple[str, str, float]]] = {}
    for o in ops:
        for cur, amt in _legs(o):
            if cur != base:
                by_bc.setdefault((o["book"], cur), []).append(
                    (o["td"], o["sd"], amt))

    def adj(book: str, cur: str, d: str) -> float:
        a = 0.0
        for td, sd, amt in by_bc.get((book, cur), ()):
            if td <= d < sd:
                a += amt
            elif sd <= d < td:
                a -= amt
        return a

    active: Dict[Tuple[str, str], str] = {}      # (book, cur) -> last td
    for o in ops:
        if in_year(o["sd"]):
            for cur, _a in _legs(o):
                if cur != base:
                    k = (o["book"], cur)
                    active[k] = max(active.get(k, ""), o["td"])
    # A book of a broker whose export the ledger reads no cash event from
    # (Webull, the generic importer): its trades move foreign cash, its
    # conversions, deposits and withdrawals are unseen — a figure built
    # on them was wrong (pre-release review M8). Refused until a
    # `CASHBOOK <book> complete` line says its .tt cash lines are all.
    _books = cash.get("books")
    unread: List[Dict[str, Any]] = []
    if _books is not None and hasattr(_books, "unread"):
        moving = {b for (b, _c) in active}
        for book, broker in _books.unread():
            done = book in _books.complete
            unread.append({"book": book, "broker": broker,
                           "complete": done, "moves": book in moving})
            if book in moving and not done:
                curs = sorted(c for (b, c) in active if b == book)
                short = book.split("/", 1)[1]
                problems.append(_p(
                    "unread", f"{book}: taxjson does not read {broker}'s "
                    f"conversions, deposits or withdrawals from its export, "
                    f"and this account moves {', '.join(curs)} in {year} — "
                    f"write each as a .tt line (FXCONV, CASHMOVE) in "
                    f"{book.split('/', 1)[0]}, then `CASHBOOK {short} "
                    f"{_COMPLETE}` to say they are all there",
                    "", book, curs[0]))
    # The remedy a missing opening names: re-closing the prior year
    # helps only when it was not closed with this ledger (backlog
    # TJ-0028: the message asked for the close that was already there).
    if carry and not carry.get("problem") and str(
            carry.get("currency") or base).upper() == base:
        reclose = (f" (the close of {year - 1} does not list it: it "
                   f"held none then, or is new)")
    else:
        reclose = f", or close {year - 1} with this ledger"
    stmt_open = {(c["book"], c["currency"]): c for c in checks
                 if c["date"] == prev_end}
    need = set(active) | {(c["book"], c["currency"]) for c in checks
                          if prev_end <= c["date"] <= y1}
    for k in sorted(need):
        if k in opening:
            continue
        book, cur = k
        if k in stmt_open:
            settled = stmt_open[k]["balance"] - adj(book, cur, prev_end)
            if abs(settled) <= TOL:
                opening[k] = {"units": 0.0, "cost": 0.0,
                              "source": f"{stmt_open[k]['where']} (zero)"}
                continue
            problems.append(_p(
                "opening", f"no opening pool for {book} {cur}: the "
                f"statement holds {M.shown(settled, 2):,.2f} {cur} (settled) at the "
                f"start of {year} and nothing gives their cost — add "
                f"`CASHOPEN {y0} {cur} {M.shown(settled, 2):.2f} <cost in {base}> "
                f"at={book.split('/', 1)[1]}` to a .tt of "
                f"{book.split('/', 1)[0]}{reclose}", y0, book, cur,
                settled))
        else:
            problems.append(_p(
                "opening", f"no opening pool for {book} {cur} — add "
                f"`CASHOPEN {y0} {cur} <settled units> <cost in {base}> "
                f"at={book.split('/', 1)[1]}` (0 0 when it held none) to a "
                f".tt of {book.split('/', 1)[0]}{reclose}", y0, book, cur))

    # ------------------------------------------------ the walk
    pool: Dict[str, List[float]] = {}            # cur -> [units, cost]
    held: Dict[Tuple[str, str], float] = {}
    owed: Dict[Tuple[str, str], List[float]] = {}   # [units, basis]
    # Units of a currency sent between your own accounts and not yet
    # recorded by the receiving one. They are still yours: their units
    # and cost stay in `pool` (issue #78) — this only tracks WHERE they
    # are, to match the arrival and to reconcile each account.
    transit: Dict[str, float] = {}
    # Units of an own departure (by its seq) an arrival walked before it
    # already took (_promise): the departure puts only the rest in
    # transit.
    promised: Dict[int, float] = {}
    # An own arrival walked before another account's departure (the
    # receiving broker credited the move first, _promise): the units
    # leave the sending account then, so they are owned once — held in
    # both until the departure, they were counted twice in T1135's
    # holdings, and a debt the arrival repaid emptied the pool while
    # the sender still held them, so the departure put them back at no
    # cost (backlog TJ-0717). `early` {departure seq: units taken
    # early}; `early_out` {(book, cur): units}: what the account's
    # statement still shows until the departure (its reconciliation).
    early: Dict[int, float] = {}
    early_out: Dict[Tuple[str, str], float] = {}
    for (book, cur), o in opening.items():
        u, c = float(o["units"]), float(o["cost"])
        if u > _EPS:
            held[(book, cur)] = u
            p = pool.setdefault(cur, [0.0, 0.0])
            p[0] += u
            p[1] += c
        elif u < -_EPS:
            owed[(book, cur)] = [-u, c]
    for cur, v in sorted(transit_in.items()):
        p = pool.setdefault(cur, [0.0, 0.0])
        p[0] += v["units"]
        p[1] += v["cost"]
        transit[cur] = transit.get(cur, 0.0) + v["units"]
    early_out.update(early_in)
    per: Dict[str, Dict[str, float]] = {}
    gain_events: List[Dict[str, Any]] = []
    borrowed: List[Dict[str, Any]] = []
    repaid: List[Dict[str, Any]] = []
    declared: List[Dict[str, Any]] = []
    recon: List[Dict[str, Any]] = []
    unstated = False                # an inflow walked at a made-up cost
    unrated: List[Tuple[str, str]] = []
    # `holdings`: (book, cur) -> [[date, units held, their cost]], the
    # state at the end of each day it changed (a debt holds none).
    fser: Dict[Tuple[str, str], List[List[Any]]] = {}
    # On trade dates (_on_trade_dates): each book's settled units less
    # its debt, the pool's average cost per unit, and the cost per unit
    # the walk gave each inflow ({(op seq, currency): cost per unit}).
    fnet: Dict[Tuple[str, str], List[List[Any]]] = {}
    favg: Dict[str, List[List[Any]]] = {}
    in_cost: Dict[Tuple[int, str], float] = {}

    def _put(series: List[List[Any]], pt: List[Any]) -> None:
        if series and series[-1][0] == pt[0]:
            series[-1] = pt
        elif not series or series[-1][1:] != pt[1:]:
            series.append(pt)

    def record(cur: str, d: str) -> None:
        """Every book's units of `cur` and their cost (the pool's
        average cost per unit, s.47) after an event of `d`."""
        p = pool.get(cur) or [0.0, 0.0]
        avg = p[1] / p[0] if p[0] > _EPS else 0.0
        for k in sorted({k for k in held if k[1] == cur}
                        | {k for k in fser if k[1] == cur}):
            u = max(held.get(k, 0.0), 0.0)
            _put(fser.setdefault(k, []), [d, M.units(u, 6), M.shown(u * avg, 2)])
        # (and the pool itself, units and cost: _trade_pool_cost; its
        # average also costs the units in transit: _transit_spans)
        _put(favg.setdefault(cur, []), [d, avg, p[0], p[1]])
        if trade_basis:
            for k in sorted({k for k in held if k[1] == cur}
                            | {k for k in owed if k[1] == cur}
                            | {k for k in fnet if k[1] == cur}):
                _put(fnet.setdefault(k, []), [d, M.units(
                    held.get(k, 0.0) - (owed.get(k) or [0.0])[0], 6)])

    def record_op(o: Dict[str, Any]) -> None:
        if holdings and o["kind"] != "check":
            for cur in sorted({c for c, _a in _legs(o) if c != base}):
                record(cur, o["sd"])
    if holdings:
        for cur in sorted({c for (_b, c) in held} | set(transit_in)
                          | ({c for (_b, c) in owed} if trade_basis
                             else set())):
            record(cur, prev_end)

    def stat(cur: str) -> Dict[str, float]:
        return per.setdefault(cur, {"acquired": 0.0, "disposed": 0.0,
                                    "gain": 0.0, "debt_gain": 0.0})

    def rate(cur: str, d: str) -> Optional[float]:
        r = rate_of(cur, d)
        if r is None:
            unrated.append((cur, d))
        return r

    def outflow(o, cur: str, x: float, r: Optional[float], mode: str,
                proceeds: Optional[float] = None) -> None:
        k = (o["book"], cur)
        if mode == "own" and o.get("seq") in early:
            # Its units an arrival walked before it already took
            # (TJ-0717): only the rest leaves now.
            pre = early.pop(o["seq"])
            early_out[k] = early_out.get(k, 0.0) - pre
            if abs(early_out[k]) <= _EPS:
                early_out.pop(k, None)
            x -= pre
            if x <= _EPS:
                return
        h = held.get(k, 0.0)
        cov = min(x, h)
        exc = x - cov
        if exc > _EPS and r is None:
            r = rate(cur, o["sd"])
            if r is None:
                return          # unrated: a problem, the event skipped
        rel = 0.0
        p = pool.setdefault(cur, [0.0, 0.0])
        if cov > _EPS:
            avg = p[1] / p[0] if p[0] > _EPS else 0.0
            rel = cov * avg
            p[0] -= cov
            p[1] -= rel
            held[k] = h - cov
            if p[0] < _EPS:
                p[0] = p[1] = 0.0
        if exc > _EPS:
            d = owed.setdefault(k, [0.0, 0.0])
            d[0] += exc
            d[1] += exc * r
            rel += exc * r
            borrowed.append({"date": o["sd"], "book": o["book"],
                             "currency": cur, "units": M.shown(exc, 2),
                             "what": o.get("desc", "")})
        s = stat(cur)
        if mode == "spend":
            pr = proceeds if proceeds is not None else (
                x * r if r is not None else rel)
            g = pr - rel
            s["disposed"] += x
            s["gain"] += g
            gain_events.append({"date": o["sd"], "book": o["book"],
                                "currency": cur, "units": M.shown(x, 2),
                                "rate": r, "gain": M.shown(g, 2),
                                "what": o.get("desc", ""), **_event_mark(o)})
        elif mode == "own":
            # Not a disposition: the units leave this account, not the
            # pool. Put back what the covered part released; the
            # overdrawn part (borrowed above at the day's rate) is now
            # yours too and joins the pool at that cost.
            p[0] += x
            p[1] += rel
            transit[cur] = transit.get(cur, 0.0) + x - promised.pop(
                o.get("seq"), 0.0)
        elif mode == "kept":
            declared.append({"date": o["sd"], "book": o["book"],
                             "currency": cur, "amount": M.shown(-x, 2),
                             "how": "kept",
                             "cost_left": M.shown(rel, 2),
                             "where": o.get("decl_where") or ""})

    def inflow(o, cur: str, x: float, cost: float) -> None:
        if x <= _EPS:
            return              # no units: nothing acquired (TJ-0722)
        k = (o["book"], cur)
        if trade_basis and x > _EPS:
            in_cost[(o.get("seq"), cur)] = cost / x
        s = stat(cur)
        s["acquired"] += x
        d = owed.get(k)
        rest = x
        if d and d[0] > _EPS:
            rep = min(x, d[0])
            avg_b = d[1] / d[0]
            k_r = cost * rep / x
            g = rep * avg_b - k_r
            d[0] -= rep
            d[1] -= rep * avg_b
            if d[0] < _EPS:
                owed.pop(k, None)
            s["debt_gain"] += g
            repaid.append({"date": o["sd"], "book": o["book"],
                           "currency": cur, "units": M.shown(rep, 2),
                           "gain": M.shown(g, 2)})
            rest = x - rep
        if rest > _EPS:
            held[k] = held.get(k, 0.0) + rest
            p = pool.setdefault(cur, [0.0, 0.0])
            p[0] += rest
            p[1] += cost * rest / x

    def arrive(o, cur: str, x: float) -> None:
        """Own-transfer units arriving: already in the pool (units and
        cost) — they only change place. A debt in the receiving account
        is repaid with them: the units are disposed of at the day's
        value (a currency gain, s.39(1.1)) and the debt settled at it
        (a gain on the debt, s.39(2)) — each its own, as the $200
        exemption is the currency's alone (backlog TJ-0724; one gain at
        the pool's average cost put both under the exemption)."""
        k = (o["book"], cur)
        p = pool.setdefault(cur, [0.0, 0.0])
        rest = x
        d = owed.get(k)
        if d and d[0] > _EPS:
            rep = min(x, d[0])
            avg = p[1] / p[0] if p[0] > _EPS else 0.0
            avg_b = d[1] / d[0]
            r = rate(cur, o["sd"])
            # No rate: a problem (unrated); walked on at the pool's cost.
            pay = r if r is not None else avg
            g = rep * (avg_b - pay)
            cg = rep * (pay - avg)
            d[0] -= rep
            d[1] -= rep * avg_b
            if d[0] < _EPS:
                owed.pop(k, None)
            p[0] -= rep
            p[1] -= rep * avg
            if p[0] < _EPS:
                p[0] = p[1] = 0.0
            s = stat(cur)
            s["debt_gain"] += g
            s["disposed"] += rep
            s["gain"] += cg
            gain_events.append({"date": o["sd"], "book": o["book"],
                                "currency": cur, "units": M.shown(rep, 2), "rate": r,
                                "gain": M.shown(cg, 2), "what": "repays a debt: " + (
                                    o.get("desc") or ("own move" if _own(o) else "brought in"))})
            repaid.append({"date": o["sd"], "book": o["book"],
                           "currency": cur, "units": M.shown(rep, 2),
                           "gain": M.shown(g, 2)})
            rest = x - rep
        if rest > _EPS:
            held[k] = held.get(k, 0.0) + rest

    def shown(book: str, cur: str) -> float:
        """The units `book` holds as its statement shows them: an own
        departure an earlier arrival took the units of (`early_out`)
        has not left it yet."""
        return held.get((book, cur), 0.0) + early_out.get((book, cur), 0.0)

    def bal(book: str, cur: str) -> float:
        return shown(book, cur) - (owed.get((book, cur)) or [0.0])[0]

    def _stable_bal_note(c: Dict[str, Any]) -> str:
        """A CASHBAL line of US dollars in a crypto exchange's book, with
        stablecoins counted as cash: the statement shows the US dollars
        and the USDC apart, and the line must give both together — the
        gap was blamed on a conversion that does not exist (backlog
        TJ-0460)."""
        broker = c["book"].split("/", 1)[-1].split(":", 1)[0]
        if not (stable_cash and c["currency"] == "USD"
                and c.get("origin") == "tt"
                and broker in ("coinbase", "kraken")):
            return ""
        return ("; or the line gives the US dollars alone: USD "
                "stablecoins are US-dollar cash here (CA-CRYPTO-02), so a "
                "crypto account's CASHBAL USD is its US dollars and its "
                "USDC (and other USD stablecoins) together")

    walk = [o for o in ops if in_year(o["sd"])]
    for c in checks:
        if prev_end <= c["date"] <= y1:
            walk.append({"kind": "check", "sd": c["date"], "td": "~",
                         "time": "~", "seq": 0, "book": c["book"],
                         "check": c})
    def _own(o: Dict[str, Any]) -> bool:
        return o["kind"] == "move" and (o.get("decl") or {}).get(
            "how") == "own"

    # The days a conversion states its clock (IB's Forex rows): an event
    # of that day with no clock of its own (a Deposits & Withdrawals
    # row, a date-only row's placeholder time) did not happen at 00:00:
    # what it brings in comes before the day's clocks, what it takes out
    # after them. Read as 00:00, a withdrawal came before the conversion
    # that funded it: a borrowing at the day's rate and a gain on
    # repaying it (backlog TJ-1041). On a day with no conversion's clock
    # the order is the rows' times, then their order.
    _conv_clock = {(o["sd"], o["td"], o["book"]) for o in walk
                   if o["kind"] == "conv" and o.get("time")}

    def _moment(o: Dict[str, Any]) -> str:
        tm = o.get("time") or ""
        if o["kind"] in ("flow", "move") and (not tm or o.get("clockless")) \
                and (o["sd"], o["td"], o["book"]) in _conv_clock:
            return "~" if float(o["amount"]) < 0 else ""
        return tm

    # One settle day: by trade date and time, an own arrival after the
    # other events of its moment; checks last.
    def _order(o: Dict[str, Any]) -> Tuple:
        return (o["sd"], 9 if o["kind"] == "check" else 0, o["td"],
                _moment(o),
                1 if _own(o) and o["amount"] > 0 else 0, o["seq"])
    walk.sort(key=_order)
    # The carried arrivals' departures (TJ-1076), first come first taken;
    # one the books do not have is refused below.
    early_missing: Dict[Tuple[str, str], float] = {}
    for (book, cur), units in sorted(early_in.items()):
        for o in walk:
            if units > _EPS and _own(o) and o["amount"] < 0 \
                    and o["book"] == book and o["currency"] == cur:
                take = min(-o["amount"], units)
                early[o["seq"]] = take
                units -= take
        if units > TOL:
            early_missing[(book, cur)] = units
    # What settles in the days after the year: a departure an arrival of
    # the year may wait for (_promise; backlog TJ-1076).
    _last = f"{year + 1}-01-{OWN_EARLY_DAYS:02d}"
    after_year = sorted((o for o in ops if y1 < o["sd"] <= _last),
                        key=_order)

    def _waits(i: int) -> bool:
        """walk[i] an own arrival that the units in transit do not cover
        while a departure of its currency comes later on its settlement
        day: the two brokers book their own trade dates (the receiving
        one the request day, the sending one the day it moved), and
        walked by trade date the arrival was refused as "only 0.00 had
        left", the departure as "never arrived" (2026-10 audit A20). The
        departure comes up to the earliest point from which its account
        holds the units until the departure's own place (no earlier than
        the arrival: the same units leave sooner, so no figure moves),
        and the arrival is walked right after it; the other events keep
        their order, so a conversion that funds the departure that day
        still comes first. Moving every own departure to the start of
        its day instead overdrew the account a same-day conversion
        funds: a debt at the day's rate, a gain on repaying it and the
        pool at spot, not at the amount paid (2026-10-25 audit
        diff-engine#2). True when walk changed."""
        o = walk[i]
        if not (_own(o) and o["amount"] > 0):
            return False
        cur, sd = o["currency"], o["sd"]
        if transit.get(cur, 0.0) + TOL >= o["amount"]:
            return False
        # The departure it waits for leaves ANOTHER account: one of its
        # own account's (a chain a -> b -> c on one day) needs this
        # arrival first, and walked before it made up a debt (backlog
        # TJ-0067). Of several, one its account holds the units for
        # (no overdraft), and of those one that holds them only by an
        # own arrival before it (the chain's next link: an account that
        # holds them from the start is left for that arrival).
        best = None
        for j in range(i + 1, len(walk)):
            d = walk[j]
            if d["sd"] != sd:
                break
            if not (_own(d) and d["amount"] < 0 and d["currency"] == cur) \
                    or d["book"] == o["book"]:
                continue
            # Its account's balance before each event from the arrival
            # to the departure's own place; the earliest point from
            # which it stays at or above the units that leave.
            bal_at = [shown(d["book"], cur)]
            for x in walk[i:j]:
                bal_at.append(bal_at[-1] + (
                    sum(a for c, a in _legs(x) if c == cur)
                    if x["kind"] != "check" and x["book"] == d["book"]
                    else 0.0))
            need, at = -d["amount"] - _EPS, j - i
            holds = bal_at[at] >= need  # else it overdraws in place
            if holds:
                while at > 0 and bal_at[at - 1] >= need:
                    at -= 1
            link = holds and any(
                _own(x) and x["amount"] > 0 and x["currency"] == cur
                and x["book"] == d["book"] for x in walk[i + 1:j])
            rank = (2 if link else 1 if holds else 0)
            if best is None or rank > best[0]:
                best = (rank, j, at)
        if best is None:
            return False
        _rank, j, at = best
        dep, arr = walk.pop(j), walk.pop(i)
        pos = i + max(at - 1, 0)
        walk.insert(pos, dep)
        walk.insert(pos + 1, arr)
        return True

    def _promise(k: int, short: float) -> str:
        """walk[k] an own arrival the units in transit fall `short` of,
        with no departure of another account later on its settlement
        day (_waits): it is walked on a later own departure, which then
        puts only the rest of its units in transit (`promised`) —
        either its own account's later that day (the units pass
        through it: a chain a -> b -> c whose middle account books the
        arrival after another one took the first units), or another
        account's that settles within OWN_EARLY_DAYS days after it
        while that account holds the units until they leave (the
        receiving broker credited the move first: the units are in the
        pool the whole time, so no figure moves; backlog TJ-0067; one
        that settles in the days after the year is carried in the close,
        `early_out`: TJ-1076). "" when promised, else why not (for the
        refusal)."""
        from datetime import date, timedelta
        o = walk[k]
        cur, sd = o["currency"], o["sd"]
        try:
            last = (date.fromisoformat(sd)
                    + timedelta(days=OWN_EARLY_DAYS)).isoformat()
        except ValueError:
            last = sd
        why = ""
        ahead = walk + after_year
        for j in range(k + 1, len(ahead)):
            d = ahead[j]
            if not (_own(d) and d["amount"] < 0 and d["currency"] == cur):
                continue
            room = (-d["amount"] - promised.get(d["seq"], 0.0)
                    - early.get(d["seq"], 0.0))
            if room + TOL < short:
                continue
            if d["sd"] == sd and d["book"] == o["book"]:
                pass                    # its own account sends them on
            elif d["sd"] == sd or d["book"] == o["book"]:
                continue
            elif d["sd"] > last:
                why = why or (f"the next move out of another of your "
                              f"accounts, {d['book']}'s on {d['sd']}, "
                              f"settles more than {OWN_EARLY_DAYS} days "
                              f"after it")
                break
            else:
                # The departure's account holds the units from now
                # until it leaves (its balance before the departure is
                # what that row adds back).
                low = min([shown(d["book"], cur)]
                          + [v for v in _running(ahead, k, j, d["book"],
                                                 cur)])
                if low + _EPS < -d["amount"]:
                    why = why or (f"{d['book']}'s move out of "
                                  f"{M.shown(-d['amount'], 2):,.2f} {cur} settles "
                                  f"later, on {d['sd']}, and {d['book']} "
                                  f"does not hold them until then")
                    continue
            take = min(short, room)
            if d["book"] != o["book"] and \
                    held.get((d["book"], cur), 0.0) + _EPS < take:
                # Another arrival already took its units early.
                why = why or (f"{d['book']} does not hold the "
                              f"{M.shown(take, 2):,.2f} {cur} until its move out on "
                              f"{d['sd']}")
                continue
            if d["book"] == o["book"]:
                promised[d["seq"]] = promised.get(d["seq"], 0.0) + take
            else:
                # Another account's departure: its units leave it now
                # (`early`, TJ-0717), never held by both accounts.
                early[d["seq"]] = early.get(d["seq"], 0.0) + take
                dk = (d["book"], cur)
                held[dk] = held.get(dk, 0.0) - take
                early_out[dk] = early_out.get(dk, 0.0) + take
            transit[cur] = transit.get(cur, 0.0) + take
            return ""
        return why or (f"no move out of another of your accounts settles "
                       f"on its day or in the {OWN_EARLY_DAYS} days after")

    def _running(ahead: List[Dict[str, Any]], k: int, j: int, book: str,
                 cur: str) -> List[float]:
        """`book`'s balance of `cur` after each event from ahead[k+1] to
        the one before ahead[j]."""
        v, out_ = shown(book, cur), []
        for x in ahead[k + 1:j]:
            if x["kind"] != "check" and x["book"] == book:
                v += sum(a for c, a in _legs(x) if c == cur)
                out_.append(v)
        return out_

    i, evid = 0, _Evidence(native, pool, owed, opening, transit_in, carry, problems, year)
    brought = partial(_brought, pool, owed, evid, stat, arrive, in_cost if trade_basis else None)
    walked: Optional[Dict[str, Any]] = None
    while i < len(walk):
        if _waits(i):
            continue
        if walked is not None:
            evid.after(walked, record_op)   # its state, before the next event
        o = walked = walk[i]
        i += 1
        if o["kind"] == "check":
            c = o["check"]
            book, cur = c["book"], c["currency"]
            if (book, cur) not in opening and (book, cur) in need:
                continue        # its missing opening is the problem
            led = bal(book, cur) + adj(book, cur, c["date"])
            gap = c["balance"] - led
            row = {"book": book, "currency": cur, "date": c["date"],
                   "statement": M.shown(c["balance"], 2),
                   "ledger": M.shown(led, 2), "gap": M.shown(gap, 2),
                   "ok": abs(gap) <= TOL,
                   "source": c.get("where") or "", "unsure": bool(c.get("unsure"))}
            recon.append(row)
            if not row["ok"]:
                problems.append(_p(
                    "reconcile",
                    _gap_text(book, cur, c, led, gap, row["source"])
                    # (worded by what the balance was read from: a
                    # statement's balance, or the opening of the export
                    # after rows that are missing)
                    + _stable_bal_note(c), c["date"], book, cur, gap))
            continue
        if o["kind"] == "flow":
            cur = o["currency"]
            if o.get("cost") is not None and o["amount"] > 0:
                inflow(o, cur, o["amount"], o["cost"])
                continue
            r = rate(cur, o["sd"])
            if r is None:
                continue
            if o["amount"] < 0:
                outflow(o, cur, -o["amount"], r, "spend")
            else:
                inflow(o, cur, o["amount"], o["amount"] * r)
            continue
        if o["kind"] == "conv":
            fc, tc = o["from_ccy"], o["to_ccy"]
            # Its commission in the base currency (conv_fee): added to
            # what the currency bought cost, taken from what the
            # currency sold fetched.
            fee = float(o.get("fee") or 0.0)
            if tc != base and o["to_amt"] <= _EPS:
                # Its commission in the currency bought took all the
                # units bought, or more (a minimum commission on a small
                # order; side_fee): nothing is acquired, and the units
                # the commission took beyond them leave the account as
                # a fee in that currency would, spent at the day's rate
                # (backlog TJ-0722: walked as a purchase of no units or
                # fewer than none, it divided by zero or held the units
                # the fee took).
                if fc != base:
                    # (as below: a value= prices it, no rate needed)
                    v = o.get("value")
                    rf = rate_of(fc, o["sd"]) if v else rate(fc, o["sd"])
                    if not v and rf is None:
                        continue
                    outflow(o, fc, o["from_amt"], rf, "spend",
                            proceeds=v or o["from_amt"] * rf)
                over = -o["to_amt"]
                if over > _EPS:
                    r = rate(tc, o["sd"])
                    if r is None:
                        continue
                    outflow(o, tc, over, r, "spend")
                notes.append(
                    f"{o['book']}: the commission of the conversion of "
                    f"{o['sd']} ({o.get('where') or o.get('desc')}) took "
                    f"all the {tc} it bought"
                    + (f" and {M.shown(over, 2):,.2f} {tc} more" if over > _EPS
                       else "")
                    + f": nothing acquired; what it paid in {fc} is the "
                    f"commission's cost, not a cost of the {tc}")
                continue
            if fc == base:
                inflow(o, tc, o["to_amt"], o["from_amt"] + fee)
            elif tc == base:
                outflow(o, fc, o["from_amt"], None, "spend",
                        proceeds=o["to_amt"] - fee)
            else:
                # An explicit value= prices the conversion: a missing
                # rate is no problem (outflow asks for one only for an
                # overdrawn part, 2026-10 audit #53).
                v = o.get("value")
                if v:
                    rf = rate_of(fc, o["sd"])   # None is fine here
                else:
                    rf = rate(fc, o["sd"])
                    if rf is None:
                        continue
                    v = o["from_amt"] * rf
                outflow(o, fc, o["from_amt"], rf, "spend", proceeds=v)
                inflow(o, tc, o["to_amt"], v + fee)
            continue
        # a move
        cur, amt = o["currency"], o["amount"]
        decl = o.get("decl")
        how = (decl or {}).get("how")
        val = (decl or {}).get("value")
        if decl is None:
            if amt > 0 and inflow_spot:
                how = "spot"
                declared.append({"date": o["sd"], "book": o["book"],
                                 "currency": cur, "amount": M.shown(amt, 2),
                                 "how": "spot (fx_cash_inflow_cost)",
                                 "where": o.get("where", "")})
            else:
                problems.append(_p("undeclared", _asked(o, cur, amt, base),
                                   o["sd"], o["book"], cur, amt))
                # Walked on (to find the other problems) as the neutral
                # reading: in at the day's rate, out at its cost.
                how = "kept" if amt < 0 else "cost" if _unstated_at_nil else "spot"
                val, unstated = 0.0 if how == "cost" else None, unstated or amt > 0
        elif how in ("spot", "cost", "proceeds"):
            declared.append({"date": o["sd"], "book": o["book"],
                             "currency": cur, "amount": M.shown(amt, 2),
                             "how": how + (f"={M.shown(val, 2):,.2f}" if val is not None
                                           else ""),
                             "where": o.get("decl_where") or ""})
        if how == "own" and amt > 0:
            t = transit.get(cur, 0.0)
            why = _promise(i - 1, amt - t) if t + TOL < amt else ""
            t = transit.get(cur, 0.0)
            if t + TOL < amt:
                problems.append(_p(
                    "own", f"{o['book']}: {M.shown(amt, 2):,.2f} {cur} came in on "
                    f"{o['sd']} as a move between your own accounts, but "
                    f"only {M.shown(t, 2):,.2f} {cur} had left one of them before "
                    f"it, and {why} — check the dates (the settlement "
                    f"dates of the two CASHMOVE lines), or declare it "
                    f"cost= / spot",
                    o["sd"], o["book"], cur, amt))
                r, unstated = rate(cur, o["sd"]), True
                if r is not None:
                    inflow(o, cur, amt, 0.0 if _unstated_at_nil else amt * r)
                continue
            take = min(amt, t)
            transit[cur] = t - take
            if amt - take > _EPS:
                # Within the tolerance more arrived than left: the
                # rounding joins the pool at no cost.
                p = pool.setdefault(cur, [0.0, 0.0])
                p[0] += amt - take
            arrive(o, cur, amt)
            continue
        if amt < 0:
            mode = {"own": "own", "kept": "kept"}.get(how, "spend")
            r = rate(cur, o["sd"]) if how == "spot" else None
            if how == "spot" and r is None:
                continue
            outflow(o, cur, -amt, r, mode,
                    proceeds=val if how == "proceeds" else None)
            continue
        if how == "cost":
            (inflow if decl is None else brought)(o, cur, amt, val)
            continue
        r = rate(cur, o["sd"])                       # spot
        if r is not None:
            inflow(o, cur, amt, amt * r)
    if walked is not None:
        evid.after(walked, record_op)

    for (book, cur), units in sorted(early_missing.items()):
        problems.append(_p(
            "own", f"{book}: {M.shown(units, 2):,.2f} {cur} reached another of your "
            f"accounts before {y0} (the close of {year - 1}), and its move "
            f"out of {book} is not in the books by {y1} — add its CASHMOVE "
            f"line, or re-close {year - 1}", y1, book, cur, units))
    # Departures that settle after the year whose arrival it walked
    # (TJ-1076): the units are the receiving account's at the close, and
    # the sender's statement still shows them.
    close_early: Dict[str, Dict[str, Dict[str, float]]] = {}
    for o in after_year:
        pre = early.get(o["seq"], 0.0)
        if pre > _EPS:
            row_ = close_early.setdefault(o["book"], {}).setdefault(
                o["currency"], {"units": 0.0})
            row_["units"] = M.units(row_["units"] + pre, 6)
            notes.append(f"{M.shown(pre, 2):,.2f} {o['currency']} arrived in another of "
                         f"your accounts in {year} before leaving "
                         f"{o['book']} on {o['sd']}: owned once, by the "
                         f"account they reached, and matched next year")
    for cur, d in sorted({(c, d) for c, d in unrated}):
        problems.append(_p("rate", f"no {cur} rate on file for {d} (or "
                           f"the 5 days before) — run `tjs run` to "
                           f"refresh the rates", d, "", cur))
    # An own move that leaves in the year and arrives after it (both
    # legs in the books: the arrival settles after December 31) is
    # still yours, in transit: carried in the close at the pool's
    # average cost and matched by the arrival next year (backlog
    # TJ-0656: refused, the year could not close). One whose arrival
    # the books do not have is refused as before.
    pending_in: Dict[str, Tuple[float, str]] = {}
    for o in ops:
        if _own(o) and o["amount"] > 0 and o["sd"] > y1:
            u, first = pending_in.get(o["currency"], (0.0, o["sd"]))
            pending_in[o["currency"]] = (u + float(o["amount"]),
                                         min(first, o["sd"]))
    close_transit: Dict[str, Dict[str, float]] = {}
    for cur, t in sorted(transit.items()):
        later, when = pending_in.get(cur, (0.0, ""))
        if t > TOL and later + TOL >= t:
            p = pool.get(cur) or [0.0, 0.0]
            avg = p[1] / p[0] if p[0] > _EPS else 0.0
            close_transit[cur] = {"units": M.units(t, 6),
                                  "cost": M.units(t * avg, 6)}
            notes.append(f"{M.shown(t, 2):,.2f} {cur} left an account as a move "
                         f"between your own accounts and arrive in "
                         f"another after {y1} ({when}): still yours, "
                         f"carried in transit at a cost of "
                         f"{M.shown(t * avg, 2):,.2f} {base}")
            continue
        if t > TOL:
            problems.append(_p(
                "own", f"{M.shown(t, 2):,.2f} {cur} left an account as a move "
                f"between your own accounts and never arrived in another "
                f"by {y1}", y1, "", cur, t))
        elif t > _EPS:
            # Within the tolerance less arrived than left: the rounding
            # leaves the pool at its average cost (no gain), so the pool
            # is what the accounts hold.
            p = pool.get(cur) or [0.0, 0.0]
            if p[0] > _EPS:
                avg = p[1] / p[0]
                p[0] -= min(t, p[0])
                p[1] = max(p[1] - t * avg, 0.0)
                if p[0] < _EPS:
                    p[0] = p[1] = 0.0
    # Every account with in-year activity needs a statement balance on
    # or after its last event to reconcile against.
    checked: Dict[Tuple[str, str], str] = {}
    for row in recon:
        k = (row["book"], row["currency"])
        checked[k] = max(checked.get(k, ""), row["date"])
    bad_books = {(p["book"], p["currency"]) for p in problems
                 if p["kind"] == "reconcile"}
    for k, last in sorted(active.items()):
        if k in opening and checked.get(k, "") < min(last, y1):
            problems.append(_p(
                "reconcile", f"{k[0]} {k[1]}: no statement balance on or "
                f"after its last {year} event ({last}) to reconcile the "
                f"ledger against — add `CASHBAL <date> {k[1]} <balance as "
                f"the statement shows it> at={k[0].split('/', 1)[1]}` "
                f"(e.g. dated {y1}) to a .tt of {k[0].split('/', 1)[0]}",
                last, k[0], k[1]))
            bad_books.add(k)
    # Overdrafts are debt only in an account that reconciles.
    for b in borrowed:
        if (b["book"], b["currency"]) in bad_books:
            problems.append(_p(
                "overdraft", f"{b['book']}: the balance went "
                f"{M.shown(b['units'], 2):,.2f} {b['currency']} below zero on "
                f"{b['date']} ({b['what']}) and the account does not "
                f"reconcile, so it cannot be told from missing cash",
                b["date"], b["book"], b["currency"], -b["units"]))

    # ------------------------------------------------ the close
    close_books: Dict[str, Dict[str, Dict[str, float]]] = {}
    for (book, cur), h in held.items():
        if h > _EPS:
            p = pool.get(cur) or [0.0, 0.0]
            avg = p[1] / p[0] if p[0] > _EPS else 0.0
            close_books.setdefault(book, {})[cur] = {
                "units": M.units(h, 6), "cost": M.units(h * avg, 6)}
    for (book, cur), d in owed.items():
        if d[0] > _EPS:
            close_books.setdefault(book, {})[cur] = {
                "units": M.units(-d[0], 6), "cost": M.units(d[1], 6)}
    # A book the year walked that ends it at zero is recorded at zero:
    # left out, the next year asked for a `CASHOPEN ... 0 0` for it
    # (backlog TJ-0028).
    for book, cur in sorted(need):
        close_books.setdefault(book, {}).setdefault(
            cur, {"units": 0.0, "cost": 0.0})
    # The close names its base currency and each book's broker account
    # (hashed, as the books do): next year checks the first and places
    # each book by the second (_carry_openings).
    close_accounts: Dict[str, str] = {}
    # A carried book whose account has no file this year keeps the
    # account the prior close recorded (TJ-0834).
    carried_acct = {b: o["account"] for (b, _c), o in opening.items()
                    if o.get("account")}
    for book in sorted(close_books):
        a = _book_account(cash.get("books"), book) or carried_acct.get(book)
        if a:
            close_accounts[book] = a
    net = sum(s["gain"] + s["debt_gain"] for s in per.values())
    status = "not_computed" if problems else "computed"
    extra: Dict[str, Any] = {}
    if holdings:
        series, avgs = fser, favg
        if trade_basis:
            series = {}
            legs: Dict[Tuple[str, str], List[Tuple[str, str, float,
                                                   Optional[float]]]] = {}
            for o in ops:
                for cur, amt in _legs(o):
                    if cur == base or o["td"] == o["sd"]:
                        continue
                    unit = in_cost.get((o.get("seq"), cur))
                    if unit is None and amt > 0 and not in_year(o["sd"]):
                        unit = _unwalked_cost(o, cur, amt, base, rate_of)
                    legs.setdefault((o["book"], cur), []).append(
                        (o["td"], o["sd"], float(amt), unit))
            for k in sorted(set(fser) | set(legs)):
                pts = _on_trade_dates(fser.get(k, []), fnet.get(k, []),
                                      favg.get(k[1], []), legs.get(k, []),
                                      prev_end, y1)
                if pts or k in fser:
                    series[k] = pts
            series, avgs = (_trade_pool_cost(series, fser, favg, prev_end),
                            _trade_averages(series, fser, favg, prev_end))
        own_moves = [o for o in ops if _own(o)]
        transit_where, transit_ends = _own_transit(
            own_moves, transit, close_transit, avgs, prev_end, y0, y1,
            trade_basis, early)
        base_rows = _base_holdings(base_ops, base_checks, base_open,
                                   base_lost, year, holdings_basis)
        for row in base_rows:
            if row["book"] in base_bad:
                row.update(ok=False, why=base_bad[row["book"]])
        extra["holdings"] = {
            "basis": holdings_basis,
            "foreign": [{"book": b, "currency": c, "points": pts}
                        for (b, c), pts in sorted(series.items())],
            "base": base_rows,
            # Own moves in transit at the year end: still yours, in no
            # book's units (TJ-0946), one entry per departure and arrival
            # book (TJ-1186, TJ-1187).
            "transit": transit_where,
            # Own moves in transit between days of the year (TJ-1129; on
            # trade dates, also those traded by its end: TJ-1157).
            "transit_spans": _transit_spans(
                own_moves, transit_in, early_in, avgs,
                y0, y1, prev_end, trade_basis) + transit_ends,
            # The base currency's, which the balances do not show (TJ-1146).
            "base_transit": _base_transit(base_ops, y0, y1, trade_basis),
            # Every [book, currency] with an opening or an event of the
            # year, walked or not: a book-less problem of a currency
            # reaches only these (t1135_cash.cash_doc; backlog TJ-1098).
            "currencies": sorted(
                set(opening)
                | {(o["book"], c) for o in ops
                   if in_year(o["sd"]) or in_year(o["td"])
                   for c, _a in _legs(o) if c != base}),
            "interest": sorted(interest, key=lambda r: (r["date"],
                                                        r["id"]))}
        if unstated and not _unstated_at_nil:
            # What the cash costs at least, by what the books state.
            extra["holdings"]["stated"] = build(
                native, cash, base, year, rate_of, country=country,
                carry=carry, inflow_spot=inflow_spot, holdings=True,
                holdings_basis=holdings_basis, income_rules=income_rules,
                _unstated_at_nil=True)["holdings"]
    doc: Dict[str, Any] = {
        **extra,
        "ledger": "v2", "label": LABEL, "status": status,
        "reliable": status == "computed", "under_audit": True,
        "year": year, "currency": base,
        "problems": problems,
        "per_currency": {c: {k: M.shown(v, 2) for k, v in s.items()}
                         for c, s in sorted(per.items())},
        "net_gain": M.shown(net, 2),
        "events": gain_events, "borrowed": borrowed, "repaid": repaid,
        "declared": [d for d in declared if d],
        "reconciliation": recon,
        "opening": {f"{b} {c}": {"units": M.shown(o["units"], 2),
                                 "cost": M.shown(o["cost"], 2),
                                 "source": o["source"]}
                    for (b, c), o in sorted(opening.items())},
        "carried_in": carried,
        "close": {"year": year, "currency": base, "books": close_books,
                  "accounts": close_accounts},
        "pools_year_end": {c: {"units": M.shown(p[0], 2),
                               "acb": M.shown(p[1], 2)}
                           for c, p in sorted(pool.items())
                           if p[0] > 0.005},
        "notes": notes,
        # lib/cash_events.collect's warnings (one event two files date
        # differently): said, never a refusal.
        "warnings": list(cash.get("warnings") or []) + decl_warnings + _unsure(recon),
        # Books whose broker's parse builds no cash event (`Books.unread`):
        # each with whether a CASHBOOK line declared its lines complete.
        "unread_books": unread,
        "stablecoins_as_cash": stable_cash,     # the model used (TJ-2614)
    }
    if close_transit:
        # Own moves in transit at the year end (TJ-0656).
        doc["close"]["transit"] = close_transit
    if close_early:
        # Own moves whose arrival came first, across the close (TJ-1076).
        doc["close"]["early_out"] = close_early
    return _assumed_withholding(doc, evid, income_rules)


def _transit_where(moves: List[Dict[str, Any]], cur: str, units: float,
                   avgs: List[List[Any]], prev_end: str, y0: str, y1: str,
                   trade_basis: bool, early: Dict[int, float]
                   ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One currency's own moves in transit at the close, for `holdings`
    (`moves`: the walk's moves between your own accounts; `units`: what
    the settled walk carries in transit; `avgs`: the pool's average cost
    per unit at the end of each day it changed, on the holdings' basis).
    Returns (the entries at the year end, the spans that end
    in the year). No book holds their units: they left the one and have
    not reached the other (backlog TJ-0946).

    An entry per departure and arrival book, each with its own dates, so
    that a sender's units join its row from its own departure and only the
    arrivals that cover them say where they go (backlog TJ-1186, TJ-1187):
    {"currency", "units", "cost", "from" ([the book it left]; empty for
    units with no departure of the year), "to" ([the book it arrives in];
    empty when the books have no arrival for it), "since" (the departure's
    date, on the holdings' basis), "arrives" (the arrival's settlement
    date), "points" (its [[date, units, cost], ...] from `since`: the cost
    at the end of each day, never the closing average on every day of it;
    backlog TJ-6506)}. The departures are the latest of the year that cover `units`
    and, on trade dates, those traded in the year that settle after it;
    the arrivals, those that settle after the year, take what left first,
    the walk's order. On trade dates an arrival traded in the year is
    already in its book: what it covers is no longer in transit at the
    year end, only until then, a `transit_spans` entry (backlog TJ-1157,
    TJ-1185). What an arrival the walk already took from a departure
    (`early` {departure seq: units}, TJ-1076) is in that arrival's book,
    not in transit (backlog TJ-1285)."""
    when = "td" if trade_basis else "sd"
    order = (lambda o: (o[when], o["sd"], o["td"], o.get("seq") or 0))
    mine = [o for o in moves if o.get("currency") == cur and o["book"]]
    queue: List[List[Any]] = []
    left = units
    for o in sorted((o for o in mine if float(o["amount"]) < 0
                     and y0 <= o["sd"] <= y1), key=order, reverse=True):
        if left <= TOL:
            break
        take = min(-float(o["amount"]), left)
        queue.insert(0, [take, o[when], o["book"]])
        left -= take
    if left > TOL:
        queue.insert(0, [left, "", ""])
    if trade_basis:
        queue += [[u, o["td"], o["book"]]
                  for o in sorted((o for o in mine if float(o["amount"]) < 0
                                   and y0 <= o["td"] <= y1 < o["sd"]),
                                  key=order)
                  for u in [-float(o["amount"]) - early.get(o.get("seq"), 0.0)]
                  if u > _EPS]
        queue.sort(key=lambda q: q[1])
    legs: Dict[Tuple[str, str, str], List[Any]] = {}
    spans: List[Dict[str, Any]] = []

    def to_leg(take: float, q: List[Any], to: str, arrives: str) -> None:
        leg = legs.setdefault((q[2], q[1], to), [0.0, arrives])
        leg[0] += take

    for o in sorted((o for o in mine if float(o["amount"]) > 0
                     and o["sd"] > y1), key=order):
        need = float(o["amount"])
        while need > _EPS and queue:
            q = queue[0]
            take = min(q[0], need)
            q[0] -= take
            need -= take
            if q[0] <= _EPS:
                queue.pop(0)
            if not trade_basis or o["td"] > y1:
                to_leg(take, q, o["book"], o["sd"])
                continue
            start = max(q[1], prev_end)
            if q[2] and take > TOL and start < o["td"]:
                spans.append({"currency": cur, "units": M.units(take, 6),
                              "from": q[2], "to": o["book"], "since": start,
                              "until": o["td"],
                              "points": _held_points(avgs, start, take, o["td"])
                              + [[o["td"], 0.0, 0.0]]})
    # What no arrival covers: a tolerance's rounding stays with the last
    # leg of its departure; more has no arrival in the books.
    for q in queue:
        same = [k for k in legs if k[:2] == (q[2], q[1])]
        if q[0] <= TOL and same:
            legs[same[-1]][0] += q[0]
        elif q[0] > TOL:
            to_leg(q[0], q, "", "")
    out = []
    for (frm, since, to), (u, arrives) in sorted(legs.items()):
        pts = _held_points(avgs, since or prev_end, u)
        out.append({"currency": cur, "units": M.units(u, 6),
                    "cost": pts[-1][2], "from": [frm] if frm else [],
                    "to": [to] if to else [], "since": since,
                    "arrives": arrives, "points": pts})
    return out, spans


def _own_transit(moves: List[Dict[str, Any]], transit: Dict[str, float],
                 close_transit: Dict[str, Dict[str, float]],
                 avgs: Dict[str, List[List[Any]]], prev_end: str, y0: str,
                 y1: str, trade_basis: bool, early: Dict[int, float]
                 ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """_transit_where of every currency: the entries at the year end, and the
    spans that end in the year. On trade dates a move that trades in the year
    and settles after it has already left or reached its book
    (_on_trade_dates), which the settled `transit` does not see (backlog
    TJ-1157, TJ-1185)."""
    where: List[Dict[str, Any]] = []
    ends: List[Dict[str, Any]] = []
    for cur in sorted({o["currency"] for o in moves}):
        t = float((close_transit.get(cur) or {}).get("units") or 0.0)
        if transit.get(cur, 0.0) > TOL and not t:
            continue            # refused (no arrival): its rows are unknown
        at_end, ended = _transit_where(moves, cur, t, avgs.get(cur) or [],
                                       prev_end, y0, y1, trade_basis, early)
        where += at_end
        ends += ended
    return where, ends


def _transit_spans(moves: List[Dict[str, Any]],
                   transit_in: Dict[str, Dict[str, float]],
                   early_in: Dict[Tuple[str, str], float],
                   favg: Dict[str, List[List[Any]]], y0: str, y1: str,
                   prev_end: str, trade_basis: bool) -> List[Dict[str, Any]]:
    """The own moves that spend days of the year in transit and arrive
    in it, for `holdings` (`moves`: the walk's moves between your own
    accounts): no book's units hold them from the end of the day they
    leave to the day before they arrive (backlog TJ-1129). Arrivals take
    what left first, the walk's order; what is left at the close is
    _transit_where's. An arrival that comes first has no days in transit.
    [{"currency", "units", "from" (the book it left; "" for units the
    prior year's close carried, when the books lack their departure),
    "to", "since", "until", "points": [[date, units, cost], ...] (the
    pool's average cost per unit, `favg`, on the holdings' basis:
    _trade_averages; the last point, at the arrival, none)}]."""
    when = "td" if trade_basis else "sd"
    out: List[Dict[str, Any]] = []
    order = (lambda o: (o["sd"], o["td"], o.get("seq") or 0))

    for cur in sorted({o["currency"] for o in moves} | set(transit_in)):
        mine = sorted((o for o in moves if o["currency"] == cur), key=order)
        # What the prior year's close left in transit: the latest
        # departures before the year that cover it.
        left = float((transit_in.get(cur) or {}).get("units") or 0.0)
        queue: List[List[Any]] = []
        for o in reversed([m for m in mine
                           if m["amount"] < 0 and m["sd"] < y0]):
            if left <= TOL:
                break
            take = min(-float(o["amount"]), left)
            queue.insert(0, [take, prev_end, o["book"]])
            left -= take
        if left > TOL:
            queue.insert(0, [left, prev_end, ""])
        # A departure whose arrival the prior year walked has no days.
        taken = {b: u for (b, c), u in early_in.items() if c == cur}
        for o in mine:
            if o["amount"] < 0 and y0 <= o["sd"] <= y1:
                u = -float(o["amount"])
                pre = min(u, taken.get(o["book"], 0.0))
                if pre > _EPS:
                    taken[o["book"]] -= pre
                    u -= pre
                if u > _EPS:
                    queue.append([u, o[when], o["book"]])
        for o in mine:
            if o["amount"] <= 0 or not y0 <= o["sd"] <= y1:
                continue
            need = float(o["amount"])
            while need > _EPS and queue:
                q = queue[0]
                take = min(q[0], need)
                q[0] -= take
                need -= take
                if q[0] <= _EPS:
                    queue.pop(0)
                start, end = max(q[1], prev_end), o[when]
                if take > TOL and start < end and end >= y0:
                    out.append({"currency": cur, "units": M.units(take, 6),
                                "from": q[2], "to": o["book"], "since": start,
                                "until": end,
                                "points": _held_points(favg.get(cur) or [], start,
                                                       take, end)
                                + [[end, 0.0, 0.0]]})
    return out


def _base_transit(ops: List[Dict[str, Any]], y0: str, y1: str,
                  trade_basis: bool) -> List[Dict[str, Any]]:
    """The base currency's own moves with days of the year in transit, for
    `holdings` (`ops`: the base-currency flows; those declared `own` carry
    "own"): each book's balance holds them neither after they leave nor
    before they arrive (backlog TJ-1146). Arrivals take what left first,
    as the foreign walk does; a departure with no arrival in the books
    (your own bank, outside them) has no days to name. [{"units", "from",
    "to", "since", "until"}]."""
    when = "td" if trade_basis else "sd"
    queue: List[List[Any]] = []
    out: List[Dict[str, Any]] = []
    for o in sorted((o for o in ops if o.get("own")),
                    key=lambda o: (o[when], o["amount"])):
        amt = float(o["amount"])
        if amt < 0:
            queue.append([-amt, o[when], o["book"]])
            continue
        while amt > _EPS and queue:
            q = queue[0]
            take = min(q[0], amt)
            q[0] -= take
            amt -= take
            if q[0] <= _EPS:
                queue.pop(0)
            if (take > TOL and q[1] < o[when] and q[1] <= y1
                    and o[when] >= y0 and q[2] != o["book"]):
                out.append({"units": M.shown(take, 2), "from": q[2],
                            "to": o["book"], "since": q[1],
                            "until": o[when]})
    return out


def headline(doc: Dict[str, Any], verdict: Optional[Dict[str, Any]]
             ) -> str:
    """The one line every output shows for the v2 result."""
    y = doc["year"]
    if doc["status"] != "computed":
        n = len(doc["problems"])
        first = doc["problems"][0]["text"] if n else ""
        return (f"FX on foreign cash: NOT COMPUTED for {y}, ledger "
                f"{LABEL} — {n} problem{'' if n == 1 else 's'}"
                + (f", first: {first}" if first else "")
                + "; no reportable figure")
    rep = (verdict or {}).get("reportable")
    # The payments at an assumed withholding rate the figure rests on
    # (`in_gain`), or, where none of the year's gain does, those the cost
    # of its cash rests on (_assumed_withholding; backlog TJ-6178).
    aw = doc.get("assumed_withholding") or []
    gain = [e for e in aw if e.get("in_gain")]
    from taxjson.lib.assumed_withholding import head, noun
    return (f"FX on foreign cash, ledger {LABEL}: computed for {y} — net "
            f"{M.shown(doc['net_gain'], 2):,.2f} {doc['currency']}"
            + (f", reportable {M.shown(rep, 2):,.2f}" if rep is not None else "")
            + (f", resting on {head(len(gain), noun(gain))}" if gain else
               f"; the cost of its cash rests on {head(len(aw), noun(aw))}" if aw else "")
            + "; review it before using it")


def warned(doc: Dict[str, Any], where: str = "") -> str:
    """How many warnings the v2 result carries, for the one-line outputs
    that show the headline and not the report (the end-of-run note, the
    `tjs sum` line): "2 warnings in reports/fx_cash.rpt" (`where`: the
    report, when one was written), "" without one. A warning was in the
    report alone and reached no screen (review round 6)."""
    n = len(doc.get("warnings") or [])
    if not n:
        return ""
    return f"{n} warning{'' if n == 1 else 's'}" + (f" in {where}" if where else "")


def render(doc: Dict[str, Any], verdict: Optional[Dict[str, Any]],
           country: str, width_: Optional[int] = None,
           cash_events: Optional[List[Dict[str, Any]]] = None) -> str:
    """The v2 report in the house layout (docs/output-style.md)."""
    from taxjson.lib import out
    from taxjson.lib.country import is_usa
    from taxjson.lib.report_fmt import fmt_money
    w = out.width() if width_ is None else width_
    base, year = doc["currency"], doc["year"]
    lines = out.wrap(headline(doc, verdict) + ".", w, "", "  ")
    lines.append("")
    rule = (verdict or {}).get("rule") or (
        "§988" if is_usa(country) else "s.39(1.1)")
    lines += out.wrap(f"FX GAINS ON CASH — {base}, tax year {year}, "
                      f"{rule}, ledger {LABEL}", w)
    lines += out.wrap("Every spend of foreign currency is a disposition; "
                      "one pooled average cost per currency across the "
                      "taxable accounts; conversions at the amount "
                      "actually paid or received; moves between your own "
                      "accounts are not dispositions; a negative balance "
                      "is a debt in that currency, realised when repaid; "
                      "each account reconciled to its statement balances.",
                      w)
    if doc.get("stablecoins_as_cash"):
        lines += out.wrap("Policy: USD stablecoins (USDC and the others) "
                          "are counted as US-dollar cash (CA-CRYPTO-02), "
                          "not as crypto-assets.", w)
    lines.append("")
    if doc["status"] != "computed":
        lines.append(f"NOT COMPUTED — {len(doc['problems'])} problem(s); "
                     f"no reportable figure")
        body = [[p["date"] or "-", p["book"] or "-", p["currency"] or "-",
                 (fmt_money(p["amount"]) if p["amount"] is not None
                  else "-"), p["kind"]]
                for p in doc["problems"]]
        lines += out.fit_table(["DATE", "BOOK", "CUR", "AMOUNT", "WHAT"],
                               body, aligns=["<", "<", "<", ">", "<"],
                               width_=w)
        lines.append("")
        for p in doc["problems"]:
            lines += out.wrap("- " + p["text"], w, "", "  ")
    else:
        body = [[c, fmt_money(s["acquired"]), fmt_money(s["disposed"]),
                 fmt_money(s["gain"]), fmt_money(s["debt_gain"])]
                for c, s in sorted(doc["per_currency"].items())]
        foot = [["NET", "", "", "", fmt_money(doc["net_gain"])]]
        if verdict is not None:
            foot.append(["REPORTABLE", "", "", "",
                         fmt_money(verdict["reportable"])])
        # UNITS IN / OUT are the currency's own units, the gains the
        # base currency's: one "All amounts CAD" over both read 10,000
        # US dollars as 10,000 CAD (backlog TJ-0458).
        lines += out.fit_table(["CUR", "UNITS IN", "UNITS OUT",
                                f"GAIN(LOSS) {base}", f"ON DEBT {base}"],
                               body, aligns=["<", ">", ">", ">", ">"],
                               foot=foot, width_=w)
        if verdict is not None:
            lines.append("")
            lines += out.wrap(f"UNITS IN / OUT: units of each currency; "
                              f"the gains in {base}. {verdict['note']}", w)
    lines += _assumed_lines(doc, w)         # (TJ-6178)
    if doc.get("opening"):
        lines.append("")
        lines.append("OPENING")
        lines += out.fit_table(
            ["BOOK CUR", "UNITS", "COST", "FROM"],
            [[k, fmt_money(v["units"]), fmt_money(v["cost"]), v["source"]]
             for k, v in doc["opening"].items()],
            aligns=["<", ">", ">", "<"], width_=w)
        lines += _assumed_lines(doc, w, carried=True)
    if doc.get("reconciliation"):
        lines.append("")
        lines.append("RECONCILIATION (statement vs ledger, trade-date "
                     f"balance; tolerance {M.shown(TOL, 2):.2f})")
        lines += out.fit_table(
            ["DATE", "BOOK", "CUR", "STATEMENT", "LEDGER", "GAP"],
            [[r["date"], r["book"], r["currency"],
              fmt_money(r["statement"]), fmt_money(r["ledger"]),
              fmt_money(r["gap"])] for r in doc["reconciliation"]],
            aligns=["<", "<", "<", ">", ">", ">"], width_=w, key=0)
    if doc.get("borrowed"):
        lines.append("")
        lines.append(f"BORROWED (a negative balance: a debt in that "
                     f"currency) — {len(doc['borrowed'])} time(s)")
        lines += out.fit_table(
            ["DATE", "BOOK", "CUR", "UNITS"],
            [[b["date"], b["book"], b["currency"], fmt_money(b["units"])]
             for b in doc["borrowed"]],
            aligns=["<", "<", "<", ">"], width_=w, key=0)
    if doc.get("declared"):
        lines.append("")
        lines.append("DECLARED MOVES")
        lines += out.fit_table(
            ["DATE", "BOOK", "CUR", "AMOUNT", "HOW"],
            [[d["date"], d["book"], d["currency"], fmt_money(d["amount"]),
              d["how"]] for d in doc["declared"]],
            aligns=["<", "<", "<", ">", "<"], width_=w, key=0)
    if doc.get("unread_books"):
        lines.append("")
        lines.append("NOT READ FROM THE EXPORT (conversions, deposits, "
                     "withdrawals)")
        lines += out.fit_table(
            ["BOOK", "BROKER", "CASH LINES"],
            [[u["book"], u["broker"],
              ("declared complete (CASHBOOK)" if u["complete"] else
               "not declared complete" + ("" if u["moves"] else
                                          " (no foreign cash moved)"))]
             for u in doc["unread_books"]],
            aligns=["<", "<", "<"], width_=w)
    for n in doc.get("warnings") or []:
        lines.append("")
        lines += out.wrap(out.label("warning", w) + n, w, "", "")
    for n in doc.get("notes") or []:
        lines.append("")
        lines += out.wrap(out.label("note", w) + n, w, "", "")
    if cash_events is not None:
        lines.append("")
        lines.append("CASH EVENTS READ")
        # A .tt CASHMOVE that declared a broker's move is shown once, on
        # that move (DECLARED BY names the line), not as a second move
        # (backlog TJ-0054); an empty list says so (TJ-0168).
        shown = [e for e in cash_events if not e.get("matched")]
        by = [str(e.get("decl_where") or "") if e.get("origin") != "tt"
              else "" for e in shown]
        if shown:
            head = ["DATE", "BOOK", "KIND", "DETAIL"] + (
                ["DECLARED BY"] if any(by) else [])
            lines += out.fit_table(
                head,
                [[e.get("date", ""), e.get("book") or "-", e["kind"],
                  _detail(e)] + ([b] if any(by) else [])
                 for e, b in zip(shown, by)],
                aligns=["<"] * len(head), drop=[4], width_=w, key=0)
        else:
            lines.append("None read from the exports or .tt lines.")
    return "\n".join(lines)


def _assumed_lines(doc: Dict[str, Any], w: int, carried: bool = False) -> List[str]:
    """render: the payments at an assumed withholding rate the figures
    rest on (`assumed_withholding`; backlog TJ-6178), a table row each:
    the year's TAX legs, each tax as its cash moved (spent; a reversal's
    negative: it came back), the gain on its spend and whether the close
    carries it on (only a computed ledger's close is recorded); or,
    `carried`, those the prior year's close carried (under OPENING), by
    what of the opening their cost is in (COST OF: a currency's units, in
    the books and in transit that hold them; a book's debt). What each
    was withheld on where the list holds both kinds (KIND), the row's id
    where two rows would otherwise read alike (ROW)."""
    from taxjson.lib import out
    from taxjson.lib import assumed_withholding as AW
    from taxjson.lib.report_fmt import fmt_money
    es = [e for e in doc.get("assumed_withholding") or [] if bool(e.get("opening")) == carried]
    if not es:
        return []
    base, nxt = doc["currency"], int(doc["year"]) + 1
    done = doc["status"] == "computed"
    kind = len({e.get("action") for e in es}) > 1
    ref = any(", row " in n for n in AW.payment_names(es))
    head = (["KIND"] if kind else []) + ["TAX"] + (["ROW"] if ref else [])

    def row(e: Dict[str, Any]) -> List[str]:
        return ([e["date"], e.get("book") or "-", e["symbol"], e["currency"]]
                + ([AW.KIND_WORDS.get(e.get("action"), "-")] if kind else [])
                + [fmt_money(e["tax"])] + ([e.get("id") or "-"] if ref else []))
    nxt_says = (f"IN {nxt}: the close carries its cost on" if done else
                f"IN {nxt}: none — the ledger is not computed, so no close is recorded and "
                f"nothing is carried into {nxt}")
    if carried:
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for e in es:
            cur = e["currency"]
            if e.get("pool"):
                at = [k.rsplit(" ", 1)[0] for k, v in (doc.get("opening") or {}).items()
                      if v.get("assumed_withholding") and k.endswith(f" {cur}")
                      and float(v["units"]) > _EPS] + (["in transit"] if e.get("transit") else [])
                groups.setdefault(f"{cur} units ({', '.join(at)})", []).append(e)
            if e.get("debt"):
                groups.setdefault(f"{e['book']} {cur} debt", []).append(e)
        lines = [""] + out.wrap(
            f"The opening cost rests on {AW.head(len(es), AW.noun(es))} that the close of "
            f"{nxt - 2} carried (tax inferred from the net; COST OF: what of the opening it "
            f"rests on; {nxt_says}):", w)
        return lines + out.fit_table(
            ["COST OF", "DATE", "BOOK", "SYMBOL", "CUR"] + head + [f"IN {nxt}"],
            [[g] + row(e) + ["yes" if e.get("closing") else "-"]
             for g, xs in groups.items() for e in xs],
            aligns=["<"] * (5 + kind) + [">"] + ["<"] * (1 + ref), width_=w, key=0)
    lines = ["", f"ASSUMED WITHHOLDING — {AW.head(len(es), AW.noun(es))}"]
    lines += out.wrap("TAX: the tax inferred from the net, as its cash moved: spent (a "
                      "reversal's negative: it came back"
                      + ("; 0.00: none spent, the payment's gross alone moved the cash"
                         if any(not e["tax"] for e in es) else "")
                      + "); GAIN ON TAX: the gain on that spend "
                      f"(- where none was); {nxt_says}.", w)
    lines += out.fit_table(
        ["DATE", "BOOK", "SYMBOL", "CUR"] + head + [f"GAIN ON TAX {base}", f"IN {nxt}"],
        [row(e) + ["-" if e.get("fx_gain") is None else fmt_money(e["fx_gain"]),
                   "yes" if e.get("closing") else "-"] for e in es],
        aligns=["<"] * (4 + kind) + [">"] + ["<"] * ref + [">", "<"], width_=w, key=0)
    gain = any(e.get("in_gain") for e in doc["assumed_withholding"])
    curs = sorted({str(e["currency"]) for e in doc["close"].get("assumed_withholding") or []})
    what = " and ".join((["The FX gain"] if gain else [])
                        + ([f"the {' and '.join(curs)} cost carried into {nxt}"] if curs else []))
    if what:
        lines += out.wrap(f"{what[0].upper()}{what[1:]} {'rest' if gain and curs else 'rests'} "
                          f"on the rate, right only where the payer withheld {AW.RATE_TEXT}. "
                          f"{AW.CONFIRMS} {AW.GIVE_RATE}", w)
    return lines


def _detail(e: Dict[str, Any]) -> str:
    k = e["kind"]
    if k == "FXCONV":
        return (f"{M.shown(e['from_amt'], 2):,.2f} {e['from_ccy']} -> "
                f"{M.shown(e['to_amt'], 2):,.2f} {e['to_ccy']}")
    if k == "CASHMOVE":
        d = e.get("decl") or {}
        how = d.get("how") or "undeclared"
        if d.get("value") is not None:
            how += f"={M.shown(d['value'], 2):,.2f}"
        return (f"{M.shown(e['amount'], 2):+,.2f} {e['currency']} {how} "
                f"{e.get('desc') or ''}").strip()
    if k == "CASHBAL":
        return f"{M.shown(e['balance'], 2):,.2f} {e['currency']} balance"
    if k == "CASHOPEN":
        return f"{M.shown(e['units'], 2):,.2f} {e['currency']} cost {M.shown(e['cost'], 2):,.2f}"
    if k == "FLOW":
        return f"{M.shown(e['amount'], 2):+,.2f} {e['currency']} {e.get('desc') or ''}"
    return e.get("text", "")
