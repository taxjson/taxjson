"""The cash-event book: what the FX-on-cash ledger v2 reads besides the
trades and income of the position books (tax-logic CA-FX-07 / US-FX-03).

A broker export says more about cash than its trades: currency
conversions, deposits and withdrawals, and the statement's own cash
balances. The parsers' position books leave all of it out (none of it
is a disposition of a security). This module gathers it into a separate
list of events, never rows of the books:

    FXCONV    a conversion: <from currency, amount> -> <to currency,
              amount>, at the base-currency amount actually paid or
              received when one side is the base currency
    CASHMOVE  cash in or out of an account: a deposit, a withdrawal, a
              transfer — signed (+ in, - out)
    CASHBAL   a statement's cash balance in one currency at the END of a
              day (trade-date basis, as the statement prints it)
    CASHOPEN  the opening balance of the ledger's year (a .tt line only)
    FLOW      a fee a cash event charged in a foreign currency

Sources (the parse's: taxjson-brokerage --cash-out writes what each file
holds to work/<account>_<broker>.cash, `cash_sidecar`, which `collect` reads;
each built by the broker's parse from the rows it read, the parser's
`cash_events` (or why not, its `cash_problem`), for the brokers the parser
registry marks `builds_cash`): IB Trades/Forex rows,
Deposits & Withdrawals and the Cash Report's Starting/Ending Cash; RBC's
cash rows (WIR/DEP/TFI ...); Questrade's conversions (an FXT row's two
legs), deposits, withdrawals, cash-only journals and stock-lending
income; Kraken's ledger (fiat funding, fiat-for-
fiat trades and its running balances); Coinbase fiat and stablecoin
moves and conversions; and `.tt` lines for whatever no export carries
(Webull, a bank account), written date first like the other dated lines:

    FXCONV <date> <from> <amount> <to> <amount> [value=<base>] [at=<book>]
    CASHMOVE <date> <cur> <signed amount> <how> [at=<book>] [row=<file:line>]
        how: own | kept | spot | cost=<base> | proceeds=<base>
    CASHOPEN <date> <cur> <signed units> <base cost> [at=<book>]
    CASHBAL <date> <cur> <balance> [at=<book>]
    CASHBOOK <book> [complete]  (whose cash the file's rows move;
                        `complete`: the book's cash lines are all of its
                        conversions, deposits and withdrawals)

A CASHMOVE line that names a move a broker export carries (same account
folder, date, currency and amount) DECLARES that move — what it was —
instead of adding one.

Every event belongs to a BOOK: one broker account's cash, named
`<account label>/<broker>` (plus `:<first 4 of the hashed broker
account>`, or more when two share those 4, when a label holds several
accounts of one broker), or a book
a `.tt` line names with `at=<name>` (a bank account kept by hand).

A line is read (`parse_line`, `FORMS`), and a broker's conversions,
moves, balances and fees built (`conv`, `move`, `balance`, `flow`), by
lib/cash_lines, which the parsers call too.
"""
from __future__ import annotations


import json
import re
from datetime import date as _date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from taxjson.project.accounts import configured_accounts, typed_account
from taxjson.lib import project_layout as _PL
from taxjson.lib.cash_lines import CashLineError, KEYWORDS, parse_line, row_token
from taxjson.model import money as M

# Parser ids (lib/brokerages/detect) -> the short name a book and an
# `at=` token use.
BROKER_SHORT = {"ib": "ib", "rbc_direct": "rbc", "questrade": "questrade",
                "webull": "webull", "coinbase": "coinbase",
                "kraken": "kraken", "generic": "generic"}


# ------------------------------------------------------------ .tt lines

def read_project_lines(root: Path, accounts: Dict[str, Any]
                       ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Every cash line of the TAXABLE accounts' .tt files (each with
    `label`, `file` and `where` "inputs/<acct>/<file>:<line>"), and the
    problems: a malformed line, a line in a sheltered account (its cash
    is outside s.39(1.1) / §988), a .tt file that cannot be read (its
    lines would be missing from the ledger)."""
    from taxjson.lib.tt_format import tt_lines
    from taxjson.lib.cli_diag import read_text_utf8
    from taxjson.lib.dated_events import _where, tt_files
    out: List[Dict[str, Any]] = []
    problems: List[str] = []
    # An entry that is no table is no account: its lines are not "not
    # taxable" (the config check names it).
    tables = configured_accounts(accounts)
    for acct in sorted(accounts or {}):
        typed = tables.get(acct)
        for tt in tt_files(_PL.inputs_dir(Path(root)) / acct):
            try:
                text = read_text_utf8(tt)
            except (OSError, ValueError) as e:
                # Said, not skipped: its CASHOPEN/CASHMOVE lines would
                # be missing and the ledger refuse for the wrong reason
                # (2026-10 audit #91).
                from taxjson.lib.brokerages.base import shown_name
                why = getattr(e, "strerror", None) or str(e)
                if why.startswith(f"{tt}: "):
                    why = why[len(f"{tt}: "):]
                problems.append(f"inputs/{acct}/{shown_name(tt)}: cannot "
                                f"be read ({why})")
                continue
            for n, raw in enumerate(tt_lines(text), 1):
                if not any(k in raw for k in KEYWORDS):
                    continue
                where = _where(acct, tt, n)
                try:
                    ev = parse_line(raw, where)
                except CashLineError as e:
                    problems.append(str(e))
                    continue
                if ev is None:
                    continue
                if typed is not None and not typed.taxable:
                    problems.append(
                        f"{where}: {ev['kind']} is a line of the FX-on-"
                        f"cash ledger; account {acct} is "
                        f"{typed.type or 'not taxable'} (its cash "
                        f"is not in it) — move the line to a taxable "
                        f"account's .tt: {ev['line']!r}")
                    continue
                from taxjson.lib.brokerages.base import shown_name
                ev.update(label=acct, file=shown_name(tt))
                out.append(ev)
    return out, problems


# ------------------------------------------------------------ events


def apply_declarations(events: List[Dict[str, Any]],
                       lines: List[Dict[str, Any]],
                       base: Optional[str] = None) -> None:
    """A .tt CASHMOVE line that matches a broker's move (the account,
    the currency, the amount within a cent, its date the move's trade
    or settlement date, and its book when it names one) declares it:
    the move takes the line's `decl` (and `decl_where`, `decl_line`), the
    line is marked `matched`. A line matching none is a move of its own.

    A Kraken Hybrid Earn row of cash (a PARKED event; not one in the
    base currency `base`) is no move and takes no line, and a line
    written for one when it was read as a cash move fits it as a line
    fits a move. So the lines are set against the moves and the PARKED
    events together (backlog TJ-4951, review round 3):
    - a line that fits PARKED events only is marked `parked` with the
      event: it declares cash that never moved (`parked_lines`);
    - a line that fits both a move and a PARKED event is marked
      `unclear` with them, and declares nothing: nothing says which row
      it was written for (a line for the Hybrid Earn row would silently
      declare the move, with another's declaration). Every line alike
      is marked, however many there are;
    - unless the line names its row (`row=<file:line>`, as the messages
      name a broker's row; any copy of a row that overlapping exports
      hold, `_rows_of`): it is set against that row alone, a move it
      declares or a PARKED event (`parked`, with `row_moved`, the moves
      alike still undeclared: the export may have changed since the row
      was named); a row that is neither, or that the line does not fit,
      marks it `row_unknown`. A PARKED event a `row=` line names still
      takes part for the lines without one: a line alike beside it is
      `unclear` in the same run, not once the first is removed.
    `refused_lines` lists what is marked, for the ledger and `tjs cash`.
    A line that declares no move and was written for a row that is a
    commission refund (an event marked `refund`, cash_lines `refund`:
    an RBC or Questrade trade rebate, read as a deposit until backlog
    TJ-5689) is marked `refund` with the event (`_mark_refunds`): the
    row's cash is in the books already, and the line would count it a
    second time. A move still undeclared that a line written for it would fit a
    PARKED event alike with is marked `row_needed`: the line asked for
    is printed with its `row=` (the ledger's question, `tt_line`), so
    that it is taken as it is copied.

    Then a move that is a stablecoin send decided in the account's
    sends.json (`send`, `send_decisions`) and that no line declared
    takes that decision's `decl`; one a line declared the other way
    (still yours against a disposition) is marked `send_conflict`. In
    place; the ledger (lib/fx_cash_v2.build) and `tjs cash` read the
    same declarations."""
    moves = [e for e in events if e["kind"] == "CASHMOVE"]
    parked = [e for e in events if e["kind"] == "PARKED" and not e.get("refund")
              and not (base and str(e["currency"]).upper() == base.upper())]

    def fits(m: Dict[str, Any], ln: Dict[str, Any]) -> bool:
        return (m.get("label") == ln.get("label")
                and str(m["currency"]).upper() == str(ln["currency"]).upper()
                and abs(m["amount"] - ln["amount"]) <= 0.01
                and ln["date"] in (m["date"], m["settle"])
                # The line's book, from its at= or its file's CASHBOOK
                # line (the folder's only book otherwise): a CASHBOOK-
                # scoped declaration matched another book's identical
                # move (2026-10 audit #85).
                and (not ln.get("book") or m.get("book") == ln.get("book")))

    def declare(m: Dict[str, Any], ln: Dict[str, Any]) -> None:
        m["decl"] = ln["decl"]
        m["decl_where"] = ln.get("where")
        m["decl_line"] = ln.get("line")
        ln["matched"] = True
    todo = [x for x in lines if x["kind"] == "CASHMOVE" and not x.get("matched")]
    for ln in [x for x in todo if x.get("row")]:
        hit = next((e for e in moves + parked
                    if ln["row"] in _rows_of(e) and fits(e, ln)
                    and (e["kind"] == "PARKED" or e.get("decl") is None)), None)
        if hit is None:
            ln["row_unknown"] = True
        elif hit["kind"] == "PARKED":
            ln["parked"] = hit
        else:
            declare(hit, ln)
    for ln in [x for x in todo if not x.get("row")]:
        cands = [m for m in moves if m.get("decl") is None
                 and m["currency"] == ln["currency"] and fits(m, ln)]
        still = [e for e in parked if fits(e, ln)]
        if cands and still:
            ln["unclear"] = {"moves": cands, "parked": still}
        elif cands:
            declare(min(cands, key=lambda e: (e["date"], e.get("line_where", ""))), ln)
        elif still:
            ln["parked"] = still[0]
    _mark_refunds([e for e in events if e.get("refund")], todo, fits)
    _mark_rows(moves, parked, todo, fits)
    for m in moves:
        send = m.get("send")
        if not send or not send.get("decision"):
            continue
        if m.get("decl") is None:
            m["decl"] = {"how": SEND_HOW[send["decision"]], "value": None}
            m["decl_where"] = f"{send['where']} ({send['id']}: {send['decision']})"
            m["decl_send"] = True
        elif not m.get("decl_send") and (
                (m["decl"].get("how") in STILL_YOURS)
                != (SEND_HOW[send["decision"]] in STILL_YOURS)):
            m["send_conflict"] = True


def _rows_of(e: Dict[str, Any]) -> List[str]:
    """Every `file:line` that names a broker's event: its own row and the
    copies of it in overlapping exports that `dedup_across_files` read
    as the same event (`_line_also`)."""
    return [r for r in [e.get("line_where")] + list(e.get("_line_also") or ()) if r]


def _mark_refunds(refunds: List[Dict[str, Any]], todo: List[Dict[str, Any]],
                  fits: Any) -> None:
    """After the lines are set against the moves (`apply_declarations`):
    a line that declares none and was written for a commission refund's
    row is marked `refund` with the row's event. Written for it: it fits
    the row as a declaration fits a move (the account, the currency, the
    amount within a cent, the row's trade or settlement date, its book
    when it names one), and its `row=`, when it has one, names the row
    (never `row_unknown` then). Whatever its amount: the statement
    balance's tolerance does not hide it. A `row=` line that names the
    refund's row and does not fit it was written for another row (another
    account's export of one file name, a deposit a line further down): it
    stays `row_unknown`, to be corrected, never deleted (the review of
    TJ-5689)."""
    for ln in todo:
        if ln.get("matched") or ln.get("parked") or ln.get("unclear"):
            continue
        hit = next((e for e in refunds if fits(e, ln)
                    and (not ln.get("row") or ln["row"] in _rows_of(e))), None)
        if hit is not None:
            ln["refund"] = hit
            ln.pop("row_unknown", None)


def refund_text(ln: Dict[str, Any]) -> str:
    """What is said of a line `apply_declarations` marked `refund`, and
    what to do about it: delete it. A line of money out (a rebate taken
    back) declares a withdrawal."""
    hit = ln["refund"]
    how = ("netted into the trade it refunds, whose row carries its cash"
           if hit.get("refund") == "booked" else
           "left UNBOOKED with its own advice, its cash in the cash events already")
    what = "withdrawal" if ln["amount"] < 0 else "deposit"
    return (f"{ln.get('where')}: `{ln.get('line')}` declares a {what} for a row that "
            f"is read as a commission refund now ({hit.get('desc')}, "
            f"{hit.get('line_where')}): the refund is {how}, so the line counts "
            f"its cash a second time — delete the line")


def refund_declarations(root: Path, cfg: Dict[str, Any], country: str, natives: Any,
                        base: str, work: Optional[Path] = None) -> List[str]:
    """What is said (`refund_text`) of each .tt CASHMOVE line written for
    a commission refund's row, of any year and any currency: what `tjs
    run` stops on. From the last run's sidecars and the .tt files
    (`collect`, with its errors); `natives()` gives the accounts' native
    rows `collect` names the books with, and is called only when an
    export holds such a row."""
    events, _books, _problems, _stable = _export_events(root, cfg, country, {}, work)
    if not any(e.get("refund") for e in events):
        return []
    cash = collect(root, cfg, country, natives(), work)
    apply_declarations(cash["events"], cash["lines"], base)
    return [text for kind, _lns, text in refused_lines(cash["lines"], base)
            if kind == "refund"]


def _mark_rows(moves: List[Dict[str, Any]], parked: List[Dict[str, Any]],
               todo: List[Dict[str, Any]], fits: Any) -> None:
    """After the lines are set against the rows (`apply_declarations`):
    a `row=` line that names a PARKED event takes `row_moved`, the rows
    of the moves alike that nothing declares (where the export was
    replaced by a longer one, the row the line was written for is one of
    them); and a move nothing declares that a line written for it (its
    trade date, currency and amount) would fit a PARKED event alike with
    is marked `row_needed`."""
    for ln in todo:
        if ln.get("row") and ln.get("parked"):
            ln["row_moved"] = [m.get("line_where") for m in moves
                               if m.get("decl") is None and m.get("line_where")
                               and fits(m, ln)]
    for m in moves:
        if m.get("decl") is None and m.get("line_where") and any(
                e.get("label") == m.get("label")
                and str(e["currency"]).upper() == str(m["currency"]).upper()
                and abs(e["amount"] - m["amount"]) <= 0.01
                and m["date"] in (e["date"], e["settle"]) for e in parked):
            m["row_needed"] = True


# What a crypto-sends decision of a stablecoin send is as a CASHMOVE
# declaration (backlog TJ-4953): a gift or a payment left your ownership
# at the day's value, as `tjs crypto-sends` values it (its `fx-cash v2`
# line's proceeds= is that value); a `self` send is still yours in a
# wallet outside the books, `kept`, the line `tjs crypto-sends` prints
# for it (not `own`: an own move must arrive in another book, and a send
# that did is paired with its arrival and has no decision). A .tt line
# of the same side (still yours: own, kept; a disposition: spot,
# proceeds=) says it more exactly and wins; one of the other side
# disagrees, and the ledger refuses.
SEND_HOW = {"gift": "spot", "payment": "spot", "self": "kept"}
STILL_YOURS = ("own", "kept")


def parked_lines(lines: List[Dict[str, Any]], base: str) -> List[Dict[str, Any]]:
    """The .tt CASHMOVE lines `apply_declarations` marked `parked`: each
    declares no broker move and fits a Kraken Hybrid Earn row of cash (a
    PARKED event of its account: the currency, the amount within a cent,
    its date, and its book when the line names one, as a declaration fits
    a move). Such a line was written when the row was read as cash
    leaving or coming in; the row is a move within Kraken, so the line
    moves cash that never moved. The ledger refuses one dated in the
    year it computes and `tjs cash` leaves it out of its list and its
    totals (backlog TJ-4951). Not a line in the base currency `base`:
    no foreign cash, and the ledger asks for no declaration of it."""
    return [ln for ln in lines if ln["kind"] == "CASHMOVE" and ln.get("parked")
            and str(ln["currency"]).upper() != base.upper()]


def parked_text(ln: Dict[str, Any]) -> str:
    """What is said of a line `parked_lines` lists (`parked_fix`: what
    to do about it)."""
    hit = ln["parked"]
    return (f"{ln.get('where')}: `{ln.get('line')}` declares a cash move that is a "
            f"Kraken Hybrid Earn row ({hit.get('desc')}, {hit.get('line_where')}) — a "
            f"Hybrid Earn row is a move within Kraken: the cash stays in "
            f"{hit.get('book') or 'its book'}, so the line moves cash that never moved")


def parked_fix(ln: Dict[str, Any]) -> str:
    """What to do about a line `parked_lines` lists: remove it. A line
    that names its row may have been written for a cash move whose row
    has moved since (the export replaced by a longer one: the line
    numbers shift), so the remedy allows that, and names the move alike
    that nothing declares when there is one (`row_moved`)."""
    if not ln.get("row"):
        return "remove the line"
    moved = [row_token(r) for r in ln.get("row_moved") or ()]
    return ("remove the line; or, where it was written for a cash move and the export "
            "has changed since (rows added above it move its line number), correct its "
            "row=" + (f" (the cash move of that day and amount that nothing declares: "
                      f"`{'`, `'.join(moved)}`)" if moved else ""))


def refused_lines(lines: List[Dict[str, Any]], base: str
                  ) -> List[Tuple[str, List[Dict[str, Any]], str]]:
    """The .tt CASHMOVE lines `apply_declarations` marked as declaring
    nothing it can take, each entry (kind, the lines, what is said of
    them): "parked", a line written for a Kraken Hybrid Earn row
    (`parked_lines`, `parked_text`); "unclear", the lines alike (one
    account, book, day, currency and amount) that fit both a cash move
    and a Hybrid Earn row, said together with every row they fit and
    the way out (`row=`); "row", a line whose `row=` names no move it
    fits; "refund", a line written for a commission refund's row
    (`refund_text`). The ledger refuses those dated in the year it computes and
    `tjs cash` leaves them out of its list and its totals."""
    out: List[Tuple[str, List[Dict[str, Any]], str]] = [
        ("parked", [ln], parked_text(ln)) for ln in parked_lines(lines, base)]
    groups: Dict[Tuple, List[Dict[str, Any]]] = {}
    for ln in lines:
        if ln["kind"] != "CASHMOVE":
            continue
        if ln.get("unclear"):
            groups.setdefault((ln.get("label"), ln.get("book"), ln["date"],
                               str(ln["currency"]).upper(), M.units(ln["amount"], 2)),
                              []).append(ln)
        elif ln.get("refund"):
            out.append(("refund", [ln], refund_text(ln)))
        elif ln.get("row_unknown"):
            out.append(("row", [ln], (
                f"{ln.get('where')}: `{ln.get('line')}` names a row "
                f"({row_token(ln['row'])}) that is no undeclared cash move of "
                f"{ln.get('label')} on that day, in that currency and of that amount — "
                f"a row is named as the ledger's messages name it (FILE:LINE, in double "
                f"quotes where the file's name holds a space): correct the row, or "
                f"remove row=")))
    for alike in groups.values():
        rows: Dict[str, List[str]] = {"moves": [], "parked": []}
        for ln in alike:
            for k in rows:
                for e in ln["unclear"][k]:
                    r = f"{e.get('desc')}, {e.get('line_where')}"
                    if r not in rows[k]:
                        rows[k].append(r)
        named = " and ".join(f"{ln.get('where')}: `{ln.get('line')}`" for ln in alike)
        first = alike[0]["unclear"]["moves"][0].get("line_where")
        out.append(("unclear", alike, (
            f"{named} — {'each fits' if len(alike) > 1 else 'the line fits'} both a "
            f"cash move ({'; '.join(rows['moves'])}) and a Kraken Hybrid Earn row "
            f"({'; '.join(rows['parked'])}) of one day and amount, and nothing says "
            f"which row {'each' if len(alike) > 1 else 'it'} was written for. A Hybrid "
            f"Earn row is a move within Kraken and takes no line: keep one line for "
            f"each cash move, with its row after it (`{row_token(first)}`), and "
            f"remove any other")))
    return out


def send_conflict_text(m: Dict[str, Any]) -> str:
    """What is said of a move `apply_declarations` marked `send_conflict`."""
    send, how = m["send"], m["decl"].get("how")
    side = {True: "still yours", False: "a disposition"}
    return (f"{m.get('decl_where')}: `{m.get('decl_line')}` declares the "
            f"{send['symbol']} sent on {m['date']} `{how}` ({side[how in STILL_YOURS]}), "
            f"and {send['where']} decides the same send `{send['decision']}` "
            f"({send['id']}: {side[SEND_HOW[send['decision']] in STILL_YOURS]}) — one of "
            f"the two is wrong: change the line, or the decision (`tjs crypto-sends "
            f"{m.get('label')} --set {send['id']}=...`)")


def send_decisions(events: List[Dict[str, Any]], sends: List[Dict[str, Any]]) -> None:
    """Each broker CASHMOVE that is a stablecoin send takes the send's
    saved decision (`sends`: lib/crypto_sends `cash_send_decisions`) as
    `send` ({"id", "decision", "where", "symbol"}), in place: the move of
    the send's account, exchange, day and coin (the event's `desc` ends
    with it) with its units out. Moves alike in all of that are as many
    as the sends alike and those carry one decision between them, or
    none is taken: nothing says which row each decides (one of two moves
    alike may be a send paired with its arrival, which has no decision),
    and the moves are marked `send_unclear` with the sends' ids (backlog
    TJ-4953)."""
    groups: Dict[Tuple, List[Dict[str, Any]]] = {}
    for s in sends:
        groups.setdefault((s["account"], s["exchange"], s["date"], s["symbol"],
                           M.units(s["quantity"], 2)), []).append(s)
    moves: Dict[Tuple, List[Dict[str, Any]]] = {}
    for e in events:
        if e["kind"] == "CASHMOVE" and e.get("origin") != "tt" and e["amount"] < 0:
            coin = str(e.get("desc") or "").rsplit(" ", 1)[-1]
            moves.setdefault((e.get("label"), e.get("broker"), e["date"], coin,
                              M.units(-e["amount"], 2)), []).append(e)
    for key, alike in groups.items():
        found = moves.get(key) or []
        if len(found) == len(alike) and len({s["decision"] for s in alike}) == 1:
            for e, one in zip(found, sorted(alike, key=lambda s: s["id"])):
                e["send"] = {k: one[k] for k in ("id", "decision", "where", "symbol")}
        elif any(s["decision"] for s in alike):
            for e in found:
                e["send_unclear"] = ", ".join(
                    f"{s['id']}: {s['decision'] or 'undecided'}"
                    for s in sorted(alike, key=lambda s: s["id"]))


UNDECLARED = "?"        # a CASHMOVE line's how, when nothing declared it


def at_token(e: Dict[str, Any], books: "Books") -> Optional[str]:
    """The `at=` a copy of the event's .tt line needs to stay in its
    book: None when a line without one, in a new .tt file of its
    account folder (no CASHBOOK line), reads into that book anyway (the
    folder's only book); else the book's name inside the folder (`alpha`
    for margin/alpha, `ib:3135` for a broker's book). A copied line of a
    book kept by hand, or of one of several broker books, lost its book
    and read into the folder's default one (backlog TJ-0889)."""
    b, label = e.get("book"), e.get("label")
    if not b or not label or not str(b).startswith(f"{label}/"):
        return None
    if books.for_tt(label, "") == b:
        return None
    return str(b)[len(str(label)) + 1:] or None


def tt_line(e: Dict[str, Any], base: Optional[str] = None,
            at: Optional[str] = None) -> Optional[str]:
    """A cash event as the .tt line that declares it (FORMS; `at`: the
    book's `at=` token, at_token, when a copy needs one to keep its
    book; `tjs cash` lists them): an FXCONV, a CASHMOVE (a broker's
    move nothing declared shows UNDECLARED where own / kept / spot /
    cost= / proceeds= goes, so the line is not copied as it is, and
    its `row=` where a line without one would be refused: `row_needed`),
    a CASHOPEN; a FLOW (the fee a cash event charged) as a `#FEE` comment
    line, which a .tt file ignores (a trade's cash leg, `leg` "trade":
    `#TRADE`; a FLOW received — a stock-lending receipt, a rebate — as a
    `#CREDIT` one, never a fee: backlog TJ-0693). None for a CASHBAL (a statement
    fact, never written by hand), a PERIOD, a NOTE, a CASHBOOK.

    `base`: the project's base currency. A broker's move IN it is no
    foreign cash and the ledger needs no declaration of it: a
    `#CASHMOVE` comment line, never UNDECLARED — `?` on a Canadian-dollar
    deposit asked for a line ledger v2 ignores (backlog TJ-0461)."""
    k = e["kind"]
    tail = f" at={at}" if at else ""
    if k == "FXCONV":
        s = (f"FXCONV {e['date']} {e['from_ccy']} {M.shown(e['from_amt'], 2):,.2f} "
             f"{e['to_ccy']} {M.shown(e['to_amt'], 2):,.2f}")
        if e.get("value") is not None:
            s += f" value={M.shown(e['value'], 2):,.2f}"
        return s + tail
    if k == "CASHMOVE":
        d = e.get("decl")
        if not d and base and str(e["currency"]).upper() == base.upper():
            return (f"#CASHMOVE {e['date']} {e['currency']} "
                    f"{M.shown(e['amount'], 2):+,.2f}")
        if not d:
            how = UNDECLARED
            if e.get("row_needed"):
                # A line without row= would fit a Kraken Hybrid Earn row
                # alike and be refused (`apply_declarations`).
                tail += " " + row_token(str(e["line_where"]))
        elif d.get("value") is not None:
            how = f"{d['how']}={M.shown(d['value'], 2):,.2f}"
        else:
            how = str(d["how"])
        return (f"CASHMOVE {e['date']} {e['currency']} "
                f"{M.shown(e['amount'], 2):+,.2f} {how}{tail}")
    if k == "CASHOPEN":
        return (f"CASHOPEN {e['date']} {e['currency']} {M.shown(e['units'], 2):,.2f} "
                f"{M.shown(e['cost'], 2):,.2f}{tail}")
    if k == "FLOW":
        # A trade's cash leg (a Coinbase Convert's stablecoin side,
        # backlog TJ-0916) is no fee; a FLOW received (a stock-lending
        # receipt, a rebate) is a credit, never a fee (backlog TJ-0693).
        if e.get("leg") == "trade":
            kw = "#TRADE"
        else:
            kw = "#CREDIT" if float(e["amount"]) > 0 else "#FEE"
        return f"{kw} {e['date']} {e['currency']} {M.shown(e['amount'], 2):+,.2f}"
    return None


def tt_comment(e: Dict[str, Any]) -> str:
    """What follows `# ` after a tt_line: a .tt line's file and line, a
    broker event's description (and where a .tt line declared it)."""
    if e.get("origin") == "tt":
        return str(e.get("where") or "")
    desc = " ".join(str(e.get("desc") or "").split())
    if e.get("decl_where"):
        desc = (desc + "; " if desc else "") + f"declared in {e['decl_where']}"
    return desc


def pair_internal(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop the moves of one statement that cancel inside it: an IB
    internal transfer between two accounts of a combined statement (the
    out and the in, same day, currency and amount), and a deposit
    advance with its cancellation. What is left unpaired stays, to be
    declared like any other move."""
    keep = [True] * len(events)
    by_class: Dict[Tuple, List[int]] = {}
    for i, e in enumerate(events):
        if e.get("kind") == "CASHMOVE" and e.get("internal"):
            # One statement: its account folder (label) and file too —
            # two accounts' statements both named activity.csv paired
            # one's transfer out with the other's transfer in (2026-10
            # audit #60). (`where` is the file's base name.)
            by_class.setdefault((e["internal"], e.get("label", ""),
                                 e.get("file", ""), e.get("where", ""),
                                 e["currency"]), []).append(i)
    for (cls, _l, _f, _w, _c), idx in by_class.items():
        pos = [i for i in idx if events[i]["amount"] > 0]
        neg = [i for i in idx if events[i]["amount"] < 0]
        used: set = set()
        for i in pos:
            best = None
            for j in neg:
                if j in used:
                    continue
                if abs(events[i]["amount"] + events[j]["amount"]) > 0.005:
                    continue
                if cls == "transfer" and events[i]["date"] != \
                        events[j]["date"]:
                    continue
                gap = abs((_d(events[i]["date"])
                           - _d(events[j]["date"])).days)
                if best is None or gap < best[0]:
                    best = (gap, j)
            if best is not None:
                used.add(best[1])
                keep[i] = keep[best[1]] = False
    return [e for i, e in enumerate(events) if keep[i]]


def _identity(e: Dict[str, Any]) -> Tuple:
    k = e["kind"]
    if k == "FXCONV":
        return (k, e.get("book"), e["date"], e["from_ccy"],
                M.units(e["from_amt"], 2), e["to_ccy"], M.units(e["to_amt"], 2))
    if k == "CASHBAL":
        return (k, e.get("book"), e["date"], e["currency"],
                M.units(e["balance"], 2))
    if k in ("CASHMOVE", "FLOW", "PARKED"):
        return (k, e.get("book"), e["date"], e["currency"],
                M.units(e["amount"], 2), e.get("desc", ""))
    return (k, id(e))


class CashIdConflict(ValueError):
    """Two exports of one book hold one broker's id with different
    content (`_id_conflicts`), of one kind or two (TJ-5225), or an ID-less
    row and an identified one of its day that each export lacks the
    other of (`_bare_conflicts`, TJ-5226): an input refused, never both
    copies booked (backlog TJ-5034). `conflicts`: what is said of each,
    the exception's text being those lines one below the other."""

    def __init__(self, conflicts: List[str]) -> None:
        super().__init__("\n".join(conflicts))
        self.conflicts = list(conflicts)


# What two copies of one broker's id must agree in, by kind (the default
# under ""): (the event's key, what a message calls it). An amount to
# the cent; the description is no part of it.
_ID_CONTENT = {
    "FXCONV": (("date", "date"), ("from_ccy", "currency sold"), ("from_amt", "amount sold"),
               ("to_ccy", "currency bought"), ("to_amt", "amount bought")),
    "": (("date", "date"), ("currency", "currency"), ("amount", "amount")),
}


def _id_differs(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """(the field, a's value, b's) of the first content two events of
    one kind and broker's id differ in (`_ID_CONTENT`: an amount by more
    than half a cent), None when they are one event."""
    for key, what in _ID_CONTENT.get(a["kind"], _ID_CONTENT[""]):
        x, y = a.get(key), b.get(key)
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            if abs(x - y) > 0.005:
                return what, f"{M.shown(x, 2):,.2f}", f"{M.shown(y, 2):,.2f}"
        elif str(x or "").upper() != str(y or "").upper():
            return what, str(x), str(y)
    return None


def _id_key(e: Dict[str, Any]) -> Optional[Tuple]:
    """(book, kind, the broker's id) of an event that carries one
    (`_broker_id`), None of one that does not."""
    bid = str(e.get("_broker_id") or "")
    return (e.get("book"), e["kind"], bid) if bid else None


def _same_event(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Two events of one broker's id are copies of one event: one kind,
    one content (`_id_differs`)."""
    return a["kind"] == b["kind"] and not _id_differs(a, b)


def _said(e: Dict[str, Any]) -> str:
    """An event's money as a message gives it: a signed amount and its
    currency, a conversion's two sides, a balance."""
    if e["kind"] == "FXCONV":
        return (f"{M.shown(e['from_amt'], 2):,.2f} {e['from_ccy']} -> "
                f"{M.shown(e['to_amt'], 2):,.2f} {e['to_ccy']}")
    if e["kind"] == "CASHBAL":
        return f"balance {M.shown(e['balance'], 2):,.2f} {e['currency']}"
    return f"{M.shown(e['amount'], 2):+,.2f} {e['currency']}"


def _where_of(e: Dict[str, Any], file: str) -> str:
    return str(e.get("line_where") or e.get("where") or file or "?")


def _id_conflict_text(book: Any, bid: str, kind_a: List[Dict[str, Any]],
                      kind_b: List[Dict[str, Any]], f1: str, f2: str) -> str:
    """What is said of one broker's id whose events in the files f1 and f2
    (`kind_a`, `kind_b`: each file's events of the id the other has no
    copy of) disagree: the pair of one kind first, by the field they
    differ in; an amount the parse derives as that; else the two kinds
    (TJ-5225). The way out deletes a row, never a file: a file taken out
    takes its other rows with it (TJ-6289)."""
    from taxjson.lib.privacy import mask_id
    pair = next(((x, y) for x in kind_a for y in kind_b if x["kind"] == y["kind"]), None)
    if pair is None:
        x, y = kind_a[0], kind_b[0]
        return (f"{book or '?'}: the broker's id {mask_id(bid)} is one {x['kind']} in "
                f"{_where_of(x, f1)} ({x.get('desc') or x['kind']}, {_said(x)}) and one "
                f"{y['kind']} in {_where_of(y, f2)} ({y.get('desc') or y['kind']}, "
                f"{_said(y)}) — one row of the broker, read as two kinds of event. One id "
                f"is one event, and booking both would count it twice: delete the wrong "
                f"copy's row from its export ({_where_of(x, f1)} or {_where_of(y, f2)}), "
                f"keeping both files (a file taken out would take its other rows with "
                f"it), then `tjs run`")
    a, b = pair
    kind = a["kind"]
    what, va, vb = _id_differs(a, b) or ("content", "", "")
    wa, wb = _where_of(a, f1), _where_of(b, f2)
    if a.get("_derived") or b.get("_derived"):
        return (f"{book or '?'}: {wa} and {wb} are one row of the broker (id "
                f"{mask_id(bid)}: {a.get('desc') or kind}), and its {what} is "
                f"derived as {va} from {f1 or '?'} and as {vb} from {f2 or '?'} — "
                f"the amount follows from the order of the account's rows of that "
                f"second, and the two exports list those rows differently. List "
                f"the second's rows in the order they happened in, the same in "
                f"both exports, keeping both files, then `tjs run`")
    return (f"{book or '?'}: the broker's id {mask_id(bid)} of one {kind} is in "
            f"two exports with different content — the copies differ in the {what}: "
            f"{va} in {wa} ({a.get('desc') or kind}) against {vb} in {wb} "
            f"({b.get('desc') or kind}). One id is one event, and booking both copies would "
            f"count it twice: delete the wrong copy's row from its export ({wa} or {wb}), "
            f"keeping both files (a file taken out would take its other rows with it), "
            f"then `tjs run`")


def _id_conflicts(events: List[Dict[str, Any]],
                  copies: Optional[Dict[int, Dict[str, Any]]] = None) -> List[str]:
    """What is said of each broker's id (one book: its events of every
    kind, backlog TJ-5225) that two files hold with different content:
    each of the two files has an event of the id that the other has no
    copy of (`_same_event`: one kind, one content). One export may give
    one id several kinds (a Kraken deposit and its fee): the other
    export's copy of the row gives the same ones. A file that holds one
    event more of an id than another (a fee the older export did not
    state) is no conflict. An amount the parse derives (`_derived`: what
    a Kraken Hybrid Earn row brought back beyond what was parked, from
    the order of the account's rows) is said as that: the exports list
    the rows of that second differently, never "different content" of
    the id. Then each ID-less event kept beside an identified one it may
    be (`_bare_conflicts`, TJ-5226), from `copies` (`_copy_map`, made
    here when not given)."""
    by: Dict[Tuple, Dict[str, List[Dict[str, Any]]]] = {}
    for e in events:
        k = _id_key(e)
        if k is not None:
            by.setdefault((k[0], k[2]), {}).setdefault(str(e.get("file") or ""), []).append(e)
    out: List[str] = []
    for (book, bid), files in by.items():
        names = sorted(files)
        for i, f1 in enumerate(names):
            for f2 in names[i + 1:]:
                a = [x for x in files[f1] if not any(_same_event(x, y) for y in files[f2])]
                b = [y for y in files[f2] if not any(_same_event(x, y) for x in files[f1])]
                if a and b:
                    out.append(_id_conflict_text(book, bid, a, b, f1, f2))
    if copies is None:
        copies = _copy_map(events)
    return out + _bare_conflicts(events, copies)


# The kinds an ID-less event is held against an identified one of
# (`_bare_conflicts`): a broker's row, never a statement's balance or a
# refund netted into its trade.
_BARE_KINDS = ("CASHMOVE", "FLOW", "FXCONV")


def _slot(e: Dict[str, Any]) -> Tuple:
    """One book, kind and day, the currency (a conversion's two) and the
    sign of the money (in or out): where an event's copy in another
    export would be (`_bare_conflicts`)."""
    if e["kind"] == "FXCONV":
        return (e.get("book"), e["kind"], e["date"], e["from_ccy"], e["to_ccy"])
    return (e.get("book"), e["kind"], e["date"], e["currency"], M.units(e["amount"], 2) > 0)


# How far apart the rows of one event restated in another export can be.
_RESTAMP_SECONDS = 1


def _spans_meet(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Whether the times two events' exports cover (`_span`: the first and
    last instant of the file's rows, UTC) meet; true where either is not
    known (a sidecar a run wrote before the times were kept: the message
    then asks for `tjs run`). Two consecutive year reports share the local
    day of the year's last evening and no instant: each lacks the other's
    rows by its dates."""
    x, y = a.get("_span"), b.get("_span")
    if not x or not y:
        return True
    return x[0] <= y[1] and y[0] <= x[1]


def _restamped(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Whether two events' own rows (`_at`, the row's UTC instant) are a
    second apart or less on one UTC day: one row restated with its fraction
    of a second rounded the other way. With nothing else in either export
    each one's time is its row's own second, and the two do not meet
    (backlog TJ-6286). Two reports of consecutive years part at midnight
    UTC: rows either side of it are two."""
    x, y = str(a.get("_at") or ""), str(b.get("_at") or "")
    if not x or not y or x[:10] != y[:10]:
        return False
    gap = datetime.fromisoformat(x) - datetime.fromisoformat(y)
    return abs(gap.total_seconds()) <= _RESTAMP_SECONDS


def _two_events_line(e: Dict[str, Any]) -> str:
    """The .tt line that books an ID-less event of its own, once its row is
    out of its export (`_bare_conflicts`): its CASHMOVE line (`?` for its
    how) or FXCONV line, a FLOW's money as a move at the day's rate."""
    if e["kind"] == "FLOW":
        return (f"CASHMOVE {e['date']} {e['currency']} "
                f"{M.shown(e['amount'], 2):+,.2f} spot")
    return tt_line(dict(e, decl=None, row_needed=False)) or ""


def _row_events(events: List[Dict[str, Any]]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """Every event of one export row (its file, and its `file:line` as
    `_where_of` gives it: a Kraken move's fee names its row in `where`):
    what removing the row from its export takes out."""
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in events:
        f = str(e.get("file") or "")
        out.setdefault((f, _where_of(e, f)), []).append(e)
    return out


def _bare_conflicts(events: List[Dict[str, Any]],
                    copies: Dict[int, Dict[str, Any]]) -> List[str]:
    """What is said of each ID-less event that no identified event
    matches (`copies`: kept as its own, `_bare_copies`) where an
    identified event of its book, kind, day, currency and sign (`_slot`)
    is held by a file that does not hold it, and its own file does not
    hold that one, the two files' times meeting (`_spans_meet`; backlog
    TJ-5226) or the two rows a second apart (`_restamped`, TJ-6286): an
    older export with no ID column holding a deposit of 100, a newer one
    the same day's deposit with its ID and 120. Each file
    covers the day and lacks the other's row: one row the broker restated
    (100 or 120) or two events (220), and the figures differ by reading:
    refused, naming both rows, as two contents of one id are
    (`_id_conflicts`). A row that is a trade's too (a Convert's cash leg,
    `leg`) is the duplicate-rows rule's, never compared here: removing it
    would remove the trade; so is a row with an event no .tt line books
    (a Hybrid Earn row's PARKED). The ways out remove a row, never a
    file (a file taken out takes its other rows with it); the one for two
    events writes every event the row books (`_row_events`: a move and
    its fee)."""
    from taxjson.lib.privacy import mask_id
    copy_in: Dict[int, Dict[str, Dict[str, Any]]] = {}
    for e in events:
        copy_in.setdefault(id(copies.get(id(e), e)), {}).setdefault(
            str(e.get("file") or ""), e)
    rows = _row_events(events)

    def kept_out(e: Dict[str, Any]) -> bool:
        f = str(e.get("file") or "")
        return any(x.get("leg") == "trade" or not _two_events_line(x)
                   for x in rows.get((f, _where_of(e, f)), [e]))
    bare: Dict[Tuple, List[Dict[str, Any]]] = {}
    known: Dict[Tuple, List[Dict[str, Any]]] = {}
    for e in events:
        if (copies.get(id(e), e) is not e or e["kind"] not in _BARE_KINDS
                or e.get("_fee_of") or kept_out(e)):
            continue        # (a commission goes with its conversion)
        (bare if _id_key(e) is None else known).setdefault(_slot(e), []).append(e)
    out: List[str] = []
    for slot, mine in bare.items():
        for e in mine:
            fe = set(copy_in[id(e)])
            hit = next(((t, f, g) for t in known.get(slot, ())
                        for f in sorted(fe - set(copy_in[id(t)]))
                        for g in sorted(set(copy_in[id(t)]) - fe, key=lambda g, t=t: (
                            not copy_in[id(t)][g].get("_broker_id"), g))
                        if _spans_meet(copy_in[id(e)][f], copy_in[id(t)][g])
                        or _restamped(copy_in[id(e)][f], copy_in[id(t)][g])), None)
            if hit is None:
                continue
            t, f, g = hit
            x, y = copy_in[id(e)][f], copy_in[id(t)][g]
            said = (f"{x.get('book') or '?'}: {_where_of(x, f)}, a row with no broker's id, is "
                    f"one {x['kind']} of {_said(x)} on {x['date']} ({x.get('desc') or x['kind']}) "
                    f"that {g} does not hold, and {_where_of(y, g)} (id "
                    f"{mask_id(str(y.get('_broker_id') or ''))}) one of {_said(y)} "
                    f"({y.get('desc') or y['kind']}) that {f} does not")
            if not x.get("_span") or not y.get("_span"):
                out.append(f"{said} — the last run recorded no times for {f} and {g} (a run "
                           f"before this version), so whether each covers the other's row is "
                           f"not known: `tjs run`, then this again")
                continue
            booked = rows.get((f, _where_of(x, f)), [x])
            lines = [_two_events_line(z) for z in booked]
            how = " (a move's how in place of `?`)" if any(ln.endswith(" ?") for ln in lines) \
                else ""
            what = (f"`{lines[0]}`" if len(lines) == 1 else
                    f"what it books, each line: {'; '.join(f'`{ln}`' for ln in lines)}")
            out.append(
                f"{said} — one row the broker "
                f"restated, or two events one export lacks: booking both would count one "
                f"row twice, booking one would leave an event out. One row: delete the "
                f"wrong copy's row from its export ({_where_of(x, f)} or {_where_of(y, g)}), "
                f"keeping both files (a file taken out would take its other rows with it). "
                f"Two events: remove the row from {f} and write {what} in a .tt file of the "
                f"account's folder{how}. Then `tjs run`")
    return out


def _id_kept(events: List[Dict[str, Any]],
             copies: Dict[int, Dict[str, Any]]) -> Set[int]:
    """The events that carry a broker's id which `dedup_across_files`
    keeps, by `id()`: of one book, kind and id (`_id_key`), a file's
    events alike in content and description are one, and each is the
    copy of an event another file holds when their content agrees
    (`_id_differs`), the one of the same description first; what is left
    is kept (an event more of the id that only the newer file holds,
    whatever its description). `copies` maps every identified source
    event to its retained event, including copies whose descriptions
    differ; ID-less rows may match any of those observed descriptions."""
    groups: Dict[Tuple, Dict[str, List[Dict[str, Any]]]] = {}
    for e in events:
        k = _id_key(e)
        if k is not None:
            groups.setdefault(k, {}).setdefault(str(e.get("file") or ""), []).append(e)
    keep: Set[int] = set()
    for files in groups.values():
        kept: List[Dict[str, Any]] = []
        for mine in files.values():
            left: List[Dict[str, Any]] = []
            for e in mine:
                hit = next((x for x in left if not _id_differs(x, e)
                            and x.get("desc") == e.get("desc")), None)
                copies[id(e)] = hit if hit is not None else e
                if hit is None:
                    left.append(e)
            free = list(kept)
            for exact in (True, False):
                rest = []
                for e in left:
                    hit = next((x for x in free if not _id_differs(x, e)
                                and (not exact or x.get("desc") == e.get("desc"))), None)
                    if hit is None:
                        rest.append(e)
                        continue
                    free = [x for x in free if x is not hit]
                    copies[id(e)] = hit
                left = rest
            kept.extend(left)
            for e in mine:
                copies[id(e)] = copies[id(copies[id(e)])]
        keep.update(id(e) for e in kept)
    return keep


def _match_copies(mine: List[Dict[str, Any]], choices: Dict[int, List[int]],
                  reserved: Set[int]) -> Dict[int, int]:
    """Match a file's ID-less rows to distinct available identified events.

    An alternating path can move an earlier match when an ID has several
    observed descriptions. Walk it iteratively: repeated identical rows
    in a large export must not exhaust Python's recursion limit.
    """
    assigned: Dict[int, int] = {}
    owner: Dict[int, int] = {}
    for e in sorted(mine, key=lambda e: (repr(_identity(e)), str(e.get("line_where", "")))):
        queue = [id(e)]
        previous: Dict[int, int] = {}
        end: Optional[int] = None
        at = 0
        while at < len(queue) and end is None:
            source = queue[at]
            at += 1
            for target in choices[source]:
                if target in reserved or target in previous:
                    continue
                previous[target] = source
                if target not in owner:
                    end = target
                    break
                queue.append(owner[target])
        while end is not None:
            source = previous[end]
            old = assigned.get(source)
            assigned[source] = end
            owner[end] = source
            end = old
    return assigned


def _bare_copies(events: List[Dict[str, Any]], copies: Dict[int, Dict[str, Any]],
                 fee_bundles: Dict[int, Tuple[Tuple[str, int], ...]]) -> None:
    """Associate ID-less observations, reserving IDs already in their file.

    A source file's distinct rows cannot consume the same event. After
    matching identified events, the remaining ID-less rows keep the
    maximum per-file multiplicity and the existing filename tie-break.
    """
    if not any(_id_key(e) is None for e in events):
        return
    targets = {id(e): e for e in copies.values()}
    candidate_ids: Dict[Tuple[Any, ...], Set[int]] = {}
    target_order: Dict[int, Tuple[str, str, str, str]] = {}
    target_fees: Dict[int, Set[Tuple[Tuple[str, int], ...]]] = {}
    reserved: Dict[str, Set[int]] = {}
    bare: Dict[str, List[Dict[str, Any]]] = {}
    for e in events:
        file = e.get("file", "")
        if _id_key(e) is None:
            bare.setdefault(file, []).append(e)
            continue
        target_id = id(copies[id(e)])
        candidate_ids.setdefault(_identity(e), set()).add(target_id)
        order = (repr(_id_key(e)), repr(_identity(e)), file, str(e.get("line_where", "")))
        target_order[target_id] = min(target_order.get(target_id, order), order)
        if id(e) in fee_bundles:
            target_fees.setdefault(target_id, set()).add(fee_bundles[id(e)])
        reserved.setdefault(file, set()).add(target_id)
    # The same observation multiset must choose the same matches even
    # when exports list those rows, or the input files, in another order.
    candidates = {k: sorted(ids, key=target_order.__getitem__) for k, ids in candidate_ids.items()}
    unmatched: Dict[Tuple[Any, ...], Dict[str, List[Dict[str, Any]]]] = {}
    for file, mine in bare.items():
        # Two otherwise equal conversions can be distinguished by their
        # attached commissions. Matching the wrong one changes which fee
        # survives with its conversion (TJ-5478). A missing fee states no
        # amount; where both copies state fees, the bundles must agree.
        choices = {id(e): [target for target in candidates.get(_identity(e), [])
                           if id(e) not in fee_bundles or target not in target_fees
                           or fee_bundles[id(e)] in target_fees[target]] for e in mine}
        matched = _match_copies(mine, choices, reserved.get(file, set()))
        for e in mine:
            if id(e) in matched:
                copies[id(e)] = targets[matched[id(e)]]
            else:
                unmatched.setdefault(_identity(e), {}).setdefault(file, []).append(e)
    for files in unmatched.values():
        keep_file = max(files, key=lambda f: (len(files[f]), f))
        kept = files[keep_file]
        for mine in files.values():
            for e, target in zip(mine, kept):
                copies[id(e)] = target


def _conversions(events: List[Dict[str, Any]]) -> Dict[Tuple, Dict[str, Any]]:
    """Each broker conversion by (label, file, book, its row): what a
    conversion's commission (a FLOW's `_fee_of`) names."""
    conv_of: Dict[Tuple, Dict[str, Any]] = {}
    for e in events:
        if e["kind"] == "FXCONV" and e.get("where"):
            conv_of.setdefault((e.get("label", ""), e.get("file", ""),
                                e.get("book"), str(e["where"])), e)
    return conv_of


def _copy_map(events: List[Dict[str, Any]],
              conv_of: Optional[Dict[Tuple, Dict[str, Any]]] = None
              ) -> Dict[int, Dict[str, Any]]:
    """Every event (by `id()`) -> the event `dedup_across_files` keeps for
    it: of one broker's id (`_id_kept`), then the ID-less ones
    (`_bare_copies`). A conversion's commission is kept with its own
    conversion, and also distinguishes otherwise identical ID-less
    conversions."""
    if conv_of is None:
        conv_of = _conversions(events)
    fee_parts: Dict[int, List[Tuple[str, int]]] = {}
    for e in events:
        if e["kind"] == "FLOW" and e.get("_fee_of"):
            conv = conv_of.get((e.get("label", ""), e.get("file", ""),
                                e.get("book"), str(e["_fee_of"])))
            if conv is not None:
                fee_parts.setdefault(id(conv), []).append((e["currency"], M.units(e["amount"], 2)))
    fee_bundles = {key: tuple(sorted(parts)) for key, parts in fee_parts.items()}
    copies: Dict[int, Dict[str, Any]] = {}
    _id_kept(events, copies)
    _bare_copies(events, copies, fee_bundles)
    return copies


def dedup_across_files(events: List[Dict[str, Any]],
                       warnings: Optional[List[str]] = None
                       ) -> List[Dict[str, Any]]:
    """Two exports of one account that overlap (a year's statement and a
    year-to-date one) carry the same cash event twice: an event repeated
    in ANOTHER file of the book is one event, the most any one file
    holds of it kept (two identical conversions in one file are two) —
    the position books' cross-file rule. An event that carries its
    broker's own ID (`_broker_id`: a Coinbase row's ID) is one event per
    ID: two exports holding the same ID overlap, two holding different
    IDs are two executions, and an ID-less copy (an older export with no
    ID column) adds only what its file holds beyond the IDs (backlog
    TJ-0865: two exports' distinct round trips alike in date and amount
    were read as one). The copies of one ID agree in their content
    (`_ID_CONTENT`: the date, the currency, the amount to the cent), and
    the copy another file holds is the same event whatever else it says;
    an ID that two files hold with different content (an export edited,
    a row the broker restated: 100 in the older copy, 120 in the newer)
    raises CashIdConflict, naming both rows, the ID (masked) and the
    field (`_id_conflicts`): both copies were booked (backlog TJ-5034);
    so does one ID that is one kind of event in one export and another
    in the other (TJ-5225), and an ID-less event kept beside an
    identified one of its day that each export lacks the other of
    (TJ-5226). The settlement date is not part
    of an event's identity; when two files date one event's settlement
    differently, a line saying so (both files, both dates) is added to
    `warnings` (2026-10 audit #86)."""
    conv_of = _conversions(events)
    copies = _copy_map(events, conv_of)
    bad = _id_conflicts(events, copies)
    if bad:
        raise CashIdConflict(bad)
    per: Dict[Tuple, Dict[str, int]] = {}
    settles: Dict[Tuple, Dict[str, str]] = {}
    for e in events:
        k = _identity(e)
        f = per.setdefault(k, {})
        f[e.get("file", "")] = f.get(e.get("file", ""), 0) + 1
        if e["kind"] in ("FXCONV", "CASHMOVE", "FLOW"):
            settles.setdefault(k, {}).setdefault(
                e.get("file", ""), str(e.get("settle") or e["date"]))
    if warnings is not None:
        for k, by_file in settles.items():
            if len(set(by_file.values())) < 2:
                continue
            files = sorted(by_file)
            e0 = next(e for e in events if _identity(e) == k)
            said = "; ".join(f"{f or '?'} settles it {by_file[f]}"
                             for f in files)
            warnings.append(
                f"{e0.get('book') or e0.get('label') or '?'}: one "
                f"{e0['kind']} of {e0['date']} is in {len(files)} files "
                f"with different settlement dates ({said}) — kept once, "
                f"dated {by_file[max(per[k], key=lambda f: (per[k][f], f))]}"
                f"; check which file is right")
    # A conversion's commission (a FLOW with `_fee_of`, the broker's row
    # of its conversion) is kept with its own conversion: deduplicated
    # apart, the file tie-break kept one file's fee and the other
    # file's conversion, and the fee then matched no kept conversion
    # (backlog TJ-0860).
    out: List[Dict[str, Any]] = []
    kept: set = set()
    fees: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    for i, e in enumerate(events):
        conv = (conv_of.get((e.get("label", ""), e.get("file", ""),
                             e.get("book"), str(e["_fee_of"])))
                if e["kind"] == "FLOW" and e.get("_fee_of") else None)
        if conv is not None:
            fees.append((i, e, conv))
            continue
        if copies[id(e)] is not e:
            continue
        out.append(e)
        kept.add(id(e))
    if fees:
        pos = {id(e): i for i, e in enumerate(events)}
        for i, e, conv in fees:
            if id(conv) in kept:
                out.append(e)
                kept.add(id(e))
        out.sort(key=lambda e: pos[id(e)])
    _note_copies(events, copies, kept)
    return out


def _note_copies(events: List[Dict[str, Any]], copies: Dict[int, Dict[str, Any]],
                 kept: Set[int]) -> None:
    """Each event `dedup_across_files` kept takes the rows of its copies
    in the other files as `_line_also`, using the associations made
    while selecting those events. A .tt CASHMOVE line may name its row
    in any of the exports (`row=`, `_rows_of`): the copy that is kept
    changes when an overlapping export is added, and a line that named
    the other was refused (review round 4, TJ-5478)."""
    for e in events:
        target = copies[id(e)]
        if e is target or id(target) not in kept or not target.get("line_where"):
            continue
        for row in _rows_of(e):
            if row not in _rows_of(target):
                target.setdefault("_line_also", []).append(row)


def _d(s: str) -> _date:
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


# ------------------------------------------------------------ books

def book_name(label: str, broker: str, account: str = "",
              several: bool = False, width: int = 4) -> str:
    """`<label>/<broker>[:<first `width` (4) of the hashed account>]`."""
    short = BROKER_SHORT.get(broker, broker)
    if account and several:
        return f"{label}/{short}:{account[:width]}"
    return f"{label}/{short}"


def _short_width(accounts: Any) -> int:
    """The shortest prefix (4 hex at least) that tells the hashed
    `accounts` apart: two accounts whose hashes share the first 4 get
    longer book names (`ib:31350`, `ib:3135a`), never one merged book."""
    accts = sorted({a for a in accounts if a})
    width = 4
    longest = max((len(a) for a in accts), default=width)
    while width < longest and \
            len({a[:width] for a in accts}) < len(accts):
        width += 1
    return width


class Books:
    """The books of the taxable accounts: which (label, broker, hashed
    broker account) each file's cash belongs to, and how a `.tt` file or
    an `at=` token picks one."""

    def __init__(self) -> None:
        # label -> {broker: set(account hashes)}
        self.seen: Dict[str, Dict[str, set]] = {}
        # (label, file name) -> broker  (CSV files of the label)
        self.file_broker: Dict[Tuple[str, str], str] = {}
        # (label, file name) -> set(account hashes) the file's rows carry
        self.file_accounts: Dict[Tuple[str, str], set] = {}
        # (label, .tt file name) -> the book its CASHBOOK line names
        self.tt_book: Dict[Tuple[str, str], str] = {}
        # books a `CASHBOOK <book> complete` line declares complete
        self.complete: set = set()

    def add(self, label: str, broker: str, account: str = "") -> None:
        self.seen.setdefault(label, {}).setdefault(broker, set()).add(
            account or "")

    def _several(self, label: str, broker: str) -> bool:
        accts = {a for a in self.seen.get(label, {}).get(broker, set())
                 if a}
        return len(accts) > 1

    def name(self, label: str, broker: str, account: str = "") -> str:
        accts = {a for a in self.seen.get(label, {}).get(broker, set())
                 if a}
        if not account and len(accts) == 1:
            account = next(iter(accts))
        return book_name(label, broker, account,
                         self._several(label, broker), _short_width(accts))

    def all_names(self, label: str) -> List[str]:
        out = []
        for broker, accts in sorted(self.seen.get(label, {}).items()):
            real = sorted(a for a in accts if a) or [""]
            for a in real:
                out.append(self.name(label, broker, a))
        return sorted(set(out))

    def unread(self) -> List[Tuple[str, str]]:
        """[(book, broker)] of every book whose broker's export the
        ledger reads no cash event from: its parse builds none (the parser
        registry's `builds_cash`, lib/brokerages/base CASH_EVENT_BROKERS;
        Webull, the generic importer). A book of theirs that moves foreign
        cash is refused until a `CASHBOOK <book> complete` line says its .tt
        cash lines are all of them (pre-release review M8)."""
        from taxjson.lib.brokerages.base import CASH_EVENT_BROKERS
        out = []
        for label in sorted(self.seen):
            for broker in sorted(self.seen[label]):
                if broker in CASH_EVENT_BROKERS:
                    continue
                accts = sorted(a for a in self.seen[label][broker]
                               if a) or [""]
                for a in accts:
                    out.append((self.name(label, broker, a), broker))
        return sorted(set(out))

    def for_file(self, label: str, file: str, account: str = ""
                 ) -> Optional[str]:
        """The book of a native row from `file` (a CSV the label's
        detection routed, or a .tt file), or None when it cannot be told
        (a .tt file in a label with several books and no name to go by)."""
        broker = self.file_broker.get((label, file))
        if broker:
            if not account:
                accts = {a for a in self.file_accounts.get(
                    (label, file), set()) if a}
                if len(accts) == 1:
                    account = next(iter(accts))
            return self.name(label, broker, account)
        return self.for_tt(label, file)

    def for_tt(self, label: str, file: str) -> Optional[str]:
        """A .tt file's book: its CASHBOOK line, else the folder's only
        book (or `<label>/tt` in a folder of .tt files only), else None —
        never guessed from the file's name."""
        named = self.tt_book.get((label, file))
        if named:
            return named
        names = self.all_names(label)
        if not names:
            return f"{label}/tt"        # a folder of .tt files only
        if len(names) == 1:
            return names[0]
        return None

    def for_at(self, label: str, at: str) -> Tuple[Optional[str], str]:
        """(book, problem) for an `at=` token: a broker's book of the
        label (`ib`, `rbc:3f2a`), else a book kept by hand under that
        name."""
        short, _, pre = at.partition(":")
        long_ = {v: k for k, v in BROKER_SHORT.items()}.get(short.lower())
        if long_ and long_ in self.seen.get(label, {}):
            accts = sorted(a for a in self.seen[label][long_] if a)
            if pre:
                hit = [a for a in accts if a.startswith(pre.lower())]
                if len(hit) != 1:
                    return None, (f"at={at} names no single {short} "
                                  f"account of {label} (books: "
                                  f"{', '.join(self.all_names(label))})")
                return self.name(label, long_, hit[0]), ""
            if len(accts) > 1:
                return None, (f"at={at}: {label} holds {len(accts)} "
                              f"{short} accounts — name one (books: "
                              f"{', '.join(self.all_names(label))})")
            return self.name(label, long_, accts[0] if accts else ""), ""
        return f"{label}/{at}", ""


# ------------------------------------------------------------ the parse's sidecar

# What taxjson-brokerage --cash-out writes beside a parse's books
# (work/<account>_<broker>.json -> work/<account>_<broker>.cash): a name
# no `*.json` glob over work/ picks up as a book.
SIDECAR_SUFFIX = ".cash"
SIDECAR_KIND = "cash_events"


def sidecar_path(parsed: Path) -> Path:
    """The cash-events sidecar of the parse whose books are `parsed`."""
    return Path(parsed).with_name(Path(parsed).stem + SIDECAR_SUFFIX)


def unbooked_refunds(parsed: Path) -> Dict[Tuple[str, str], Tuple[float, str]]:
    """{(the file, the hash) of the row's key: (its cash, its currency)} for
    each commission refund the parse whose books are `parsed` left UNBOOKED
    (its sidecar's events marked `refund`, each with its row's key, `_row`:
    cash_lines `refund`); none where the parse wrote no sidecar (a
    corporate-action stage). What a .tt line that books such a row is held
    against (lib/booked_rows `misbooked_refunds`), on the key a booking
    matches by: two exports whose shown names are one (a masked account
    number) on one line stay two rows."""
    from taxjson.lib.brokerages.base import row_key_parts
    try:
        doc = json.loads(sidecar_path(parsed).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = doc.get("files") if isinstance(doc, dict) else None
    out: Dict[Tuple[str, str], Tuple[float, str]] = {}
    for f in files or []:
        for e in f.get("events", []):
            parts = row_key_parts(e.get("_row")) if e.get("refund") == "unbooked" else None
            if parts is not None:
                out[(parts[0], parts[2])] = (e["amount"], str(e["currency"]))
    return out


def cash_sidecar(broker: str, account: str, paths: List[Path], country: str,
                 built: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 problems: Optional[Dict[str, str]] = None,
                 spans: Optional[Dict[str, Tuple[str, str]]] = None) -> Dict[str, Any]:
    """The cash-events sidecar of one parse (taxjson-brokerage --cash-out):
    for each of `paths` (one broker group's exports), its name as the run
    lists it (`name`), as diagnostics show it (`file`, `shown_name`), its
    events and `problem`: a cell the parse cannot read for them is a
    problem of that file, never a refused parse (the events read cells the
    parse itself never reads). Every parse writes one, Webull's and the
    generic importer's empty: `collect` still sees their files. `country`
    decides the stablecoin basis, recorded for `collect` to check. `built`:
    the events the parse built of a file (the parser's `cash_events`, by
    `str` of its path), taken as they are; a file of a broker whose parse
    builds them (CASH_EVENT_BROKERS) without them is that file's problem,
    never an empty list read as no events; another broker's files have
    none. `problems`: why the parse could not build a file's events (the
    parser's `cash_problem`, by `str` of its path, worded as `type:
    message`): that file's problem, its events none. `spans`: the first and
    last instant of a file's rows (the parser's `cash_span`), its `span`,
    where the parser reads it (TJ-5226)."""
    from taxjson.lib.brokerages.base import CASH_EVENT_BROKERS, shown_name
    from taxjson.lib.country import stablecoin_model
    stable_cash = stablecoin_model(country) == "cash"
    files: List[Dict[str, Any]] = []
    for p in sorted(Path(x) for x in paths):
        entry: Dict[str, Any] = {"name": p.name, "file": shown_name(p), "events": [],
                                 "problem": ""}
        if problems and problems.get(str(p)):
            entry["problem"] = problems[str(p)]
        elif built and str(p) in built:
            entry["events"] = list(built[str(p)])
        elif broker in CASH_EVENT_BROKERS:
            entry["problem"] = (f"ValueError: the cash events of {broker}'s exports are "
                                f"its parse's (taxjson-brokerage --cash-out): none for "
                                f"this file")
        if spans and spans.get(str(p)):
            entry["span"] = list(spans[str(p)])
        files.append(entry)
    return {"files": files,
            "metadata": {"kind": SIDECAR_KIND, "account": account, "brokerage": broker,
                         "stablecoins_as_cash": stable_cash,
                         "input_files": sorted(p.name for p in map(Path, paths))}}


def _missing(label: str, group: str, rel: str) -> str:
    return (f"no cash events recorded for the {group} exports of taxable account "
            f"{label!r} ({rel}) — run `tjs run` first; a ledger without them would be "
            f"partial")


def _sidecar_files(work: Path, label: str, stable_cash: bool
                   ) -> List[Tuple[str, str, Dict[str, Any]]]:
    """(broker, its parser id; the file's entry) for every export of the
    taxable account `label` the last run parsed, from its sources list and
    each broker group's sidecar (`cash_sidecar`). ValueError naming `tjs
    run` for a list or a sidecar that is missing, cannot be read, or does
    not match the other (a run cut short, a sidecar of another basis)."""
    from taxjson.lib.check_dates import sources
    lst = work / f"{label}_sources.list"
    if not lst.is_file():
        raise ValueError(_missing(label, "broker", f"work/{lst.name}"))
    listed: Dict[str, Set[str]] = {}
    for line in lst.read_text(encoding="utf-8").splitlines():
        kind, _, name = line.partition("/")
        if name and kind not in ("setting", "map", "moves", "tt"):
            listed.setdefault(kind, set()).add(name)
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    for kind, group, parsed in sources(work, label):
        if kind != "broker":
            continue
        side = sidecar_path(parsed)
        rel = f"work/{side.name}"
        try:
            doc = json.loads(side.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(_missing(label, group, rel)) from None
        except (OSError, ValueError) as e:
            raise ValueError(f"{rel} cannot be read ({e}) — run `tjs run` to rebuild "
                             f"it; a ledger without it would be partial") from None
        md = doc.get("metadata") if isinstance(doc, dict) else None
        files = doc.get("files") if isinstance(doc, dict) else None
        if (not isinstance(md, dict) or md.get("kind") != SIDECAR_KIND
                or not isinstance(files, list)
                or not all(isinstance(f, dict) and isinstance(f.get("events"), list)
                           for f in files)):
            raise ValueError(f"{rel} is no cash-events file — run `tjs run` to rebuild it")
        names = {str(f.get("name")) for f in files}
        if names != listed.get(group, set()):
            raise ValueError(f"{rel} names other exports than the last run's "
                             f"work/{lst.name} — run `tjs run` first")
        if bool(md.get("stablecoins_as_cash")) != stable_cash:
            raise ValueError(f"{rel} was read with stablecoins as "
                             f"{'cash' if md.get('stablecoins_as_cash') else 'property'}, "
                             f"the project's country now books them as "
                             f"{'cash' if stable_cash else 'property'} — run `tjs run` first")
        out += [(str(md.get("brokerage") or ""), f["name"], f) for f in files]
    return out


# ------------------------------------------------------------ collection

def _export_events(root: Path, cfg: Dict[str, Any], country: str,
                   native_by_label: Dict[str, List[Dict[str, Any]]],
                   work: Optional[Path] = None) -> Tuple[List[Dict[str, Any]], "Books",
                                                         List[str], bool]:
    """(the exports' cash events, each with `label`, `broker`, `file` and
    `book`, before any dedup; the Books; the problems; the stablecoin
    basis) of the taxable accounts, from the last run's sidecars
    (`collect`'s first half, and all `id_conflicts` reads)."""
    from taxjson.lib.country import stablecoin_model
    from taxjson.lib.rename_migration import _has_inputs
    # (A missing country refused, as everywhere past the parse.)
    stable_cash = stablecoin_model(country) == "cash"
    work = Path(work) if work is not None else Path(root) / "work"
    accounts = cfg.get("accounts") or {}
    books = Books()
    events: List[Dict[str, Any]] = []
    problems: List[str] = []
    for label in sorted(accounts):
        acfg = typed_account(accounts.get(label), label)
        if not acfg.taxable:
            continue
        for row in native_by_label.get(label, []):
            src = re.sub(r"#\d+$", "", str(row.get("source") or ""))
            sa = str(row.get("source_account") or "")
            books.file_accounts.setdefault((label, src), set()).add(sa)
        # (an activity export: a positions report records no cash events,
        # and no run would cure asking for them: TJ-6002)
        if not _has_inputs(Path(root), label, tt=False):
            continue
        # The folder's files in its order (`tjs run`'s input_files), each
        # under the broker its detection routed it to.
        for broker, _n, entry in sorted(_sidecar_files(work, label, stable_cash),
                                        key=lambda x: x[1]):
            name = str(entry.get("file") or "")
            books.file_broker[(label, name)] = broker
            for a in books.file_accounts.get((label, name), {""}):
                books.add(label, broker, a)
            if entry.get("problem"):
                problems.append(f"{label}/{name}: its cash events could "
                                f"not be read ({entry['problem']})")
                continue
            found = [dict(ev) for ev in entry["events"]]
            span = entry.get("span")
            for ev in found:
                ev["label"] = label
                ev["broker"] = broker
                ev["file"] = name
                if isinstance(span, list) and len(span) == 2:
                    ev["_span"] = tuple(str(x) for x in span)   # (`_bare_conflicts`)
                acct = ev.get("account") or ""
                books.add(label, broker, acct)
            events.extend(found)
    for ev in events:
        acct = ev.get("account") or ""
        if not acct:
            accts = {a for a in books.file_accounts.get(
                (ev["label"], ev["file"]), set()) if a}
            if len(accts) == 1:
                acct = next(iter(accts))
        ev["book"] = books.name(ev["label"], ev["broker"], acct)
    return events, books, problems, stable_cash


def id_conflicts(root: Path, cfg: Dict[str, Any], country: str,
                 work: Optional[Path] = None) -> List[str]:
    """What `collect` would refuse for (`CashIdConflict.conflicts`): each
    broker's id that two exports of a taxable account hold with
    different content, from the last run's sidecars alone (no .tt line,
    no send decision). For `tjs run`'s ATTENTION and the checklist,
    which read no other cash event. ValueError as `collect`'s when the
    sidecars are missing or not the run's."""
    events, _books, _problems, _stable = _export_events(root, cfg, country, {}, work)
    return _id_conflicts(pair_internal(events))


def collect(root: Path, cfg: Dict[str, Any], country: str,
            native_by_label: Dict[str, List[Dict[str, Any]]],
            work: Optional[Path] = None) -> Dict[str, Any]:
    """Every cash event of the taxable accounts: {"events": [...] (each
    with `label` and `book`), "lines": [...] (the .tt cash lines, `book`
    resolved where it can be), "books": Books, "problems": [...]}.
    `native_by_label`: the accounts' native rows (their `source` and
    `source_account` tell each CSV's accounts). The events of the exports
    are the last run's parse's (`cash_sidecar`, in `work`, root/work by
    default; `_export_events`), in the order of the account folder's
    files: ValueError naming `tjs run` when one is missing
    (`_sidecar_files`), CashIdConflict when two exports hold one
    broker's id with different content (`dedup_across_files`). Whether
    they are as new as the inputs is the caller's to refuse (cli/books_checks
    `_refuse_cash_older_than_inputs`)."""
    events, books, problems, stable_cash = _export_events(root, cfg, country,
                                                          native_by_label, work)
    work = Path(work) if work is not None else Path(root) / "work"
    accounts = cfg.get("accounts") or {}
    warnings: List[str] = []
    events = dedup_across_files(pair_internal(events), warnings)
    if stable_cash:
        # A stablecoin send's crypto-sends decision (backlog TJ-4953).
        from taxjson.lib import crypto_sends as CS
        try:
            send_decisions(events, CS.cash_send_decisions(
                Path(root), cfg, work,
                {(label, broker) for (label, _n), broker in books.file_broker.items()}))
        except (OSError, ValueError) as e:
            problems.append(str(e))
    lines, lp = read_project_lines(root, accounts)
    problems.extend(lp)
    for ev in [x for x in lines if x["kind"] == "CASHBOOK"]:
        b, why = books.for_at(ev["label"], ev["book_name"])
        k = (ev["label"], ev["file"])
        if why:
            problems.append(f"{ev['where']}: {why}")
        elif k in books.tt_book and books.tt_book[k] != b:
            problems.append(f"{ev['where']}: a second CASHBOOK in "
                            f"{ev['file']} names another book ("
                            f"{books.tt_book[k]}) — one file, one account's "
                            f"cash; split the file")
        else:
            books.tt_book[k] = b
        if b and ev.get("complete"):
            books.complete.add(b)
    lines = [x for x in lines if x["kind"] != "CASHBOOK"]
    for ev in lines:
        if ev.get("at"):
            b, why = books.for_at(ev["label"], ev["at"])
        else:
            b = books.for_tt(ev["label"], ev["file"])
            why = "" if b else (
                f"its account folder holds several books "
                f"({', '.join(books.all_names(ev['label'])) or 'none'}) "
                f"— add at=<book>, or a CASHBOOK <book> line to the file")
        ev["book"] = b
        ev["book_problem"] = why
    return {"events": events, "lines": lines, "books": books,
            "problems": problems, "warnings": warnings,
            "stablecoins_as_cash": stable_cash}
