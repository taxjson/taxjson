"""The check beside the books of the other reading of an option assignment's
delivery (CA-OPT-08; TJ-3223, TJ-6296, TJ-6297, TJ-6299).

The books pair each assignment with its own stock rows as engine/assign does,
and keep their figures. The gains pass across accounts (the one filed, lib/
pipeline `_say_assignment_readings`) asks this check, after the books are
computed: the same rows are walked again, from copies, under the other reading
(engine/ca/assign_reading `swept`), and where it gives another figure of a
sale or a holding than the books, the run says both, one line per underlying,
with the rows each reading takes and what to check on the broker's statement
(`reading_lines`). Where an option is in another currency than the books',
the strike is read in its own, and then, as the books read it, against the
converted price: a line has what each gives (TJ-6417). It offers no line to
write: one written as the statement has it can walk right books wrong, the
two readings then agreeing and the check silent (backlog TJ-6321). Where the
two agree nothing is said. No figure of the books is read from a walk here:
the books' result was complete before the first one started, and the check
never writes to it (provisional: owner question, TJ-6347, any figure of a sale
or a holding is said)."""

from __future__ import annotations

import contextlib
import copy
import io
from decimal import Decimal
from typing import (TYPE_CHECKING, Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence,
                    Set, Tuple)

from taxjson.lib import once
from taxjson.lib.option_symbols import exercise_target, is_option_symbol, parse_option_underlying
from taxjson.lib.out import END_OF_RUN_MARK
from taxjson.lib.pool_eps import pool_qty_eps
from taxjson.lib.readiness import ASSIGNMENT_NOT_COMPARED
from taxjson.lib.report_fmt import fmt_qty
from taxjson.model import money as M
from taxjson.rules import ids as R
from taxjson.engine.assign import _assign_delivery_shares, _assign_direction
from taxjson.engine.ca.assign_reading import _SweptLedger, booked_swept, swept

if TYPE_CHECKING:
    from taxjson.model.transaction import TaxTransaction
    from taxjson.engine.ca.holders import AssignReading, _CanadaBooks, _CanadaRun
    from taxjson.engine.ca.taxrules import _AssignReplay
    from taxjson.engine.premium_ledger import _AssignPremiumLedger

    Walker = Callable[[Optional[AssignReading]], _AssignReplay]

# The topic of the check's lines (lib/out ATTENTION_TOPICS), after
# `warning: ATTENTION: ` and the end-of-run mark (lib/first_run).
TOPIC = "assignment delivery: "
LINE_HEAD = f"warning: ATTENTION: {END_OF_RUN_MARK}{TOPIC}"
RULE = R.CA_OPT_08
_WINDOW = "which takes every row at its strike from 3 days before to 7 days after"
# The same where an option is in another currency than the books' (TJ-6417):
# the reading by the strike in its own, the one by the converted price
# (`booked_swept`), and what introduces that one after the other's sentences.
_WINDOW_OWN = ("which takes every row at its strike, in the option's own currency, from 3 days "
               "before to 7 days after")
_WINDOW_BOOKED = ("which goes by the price in the books' currency, the quantity and the day, from "
                  "3 days before to 7 days after")
_THIRD = "Read a third way, by the price in the books' currency: "
# How the books tell a delivery, and how where the strike is in another currency.
_BY = "a mark, its strike or its quantity"
_BY_CONVERTED = "a mark, its quantity or its strike against the price in the books' currency"
# How a group's last sentence ends: no line to write is offered (the module's
# docstring).
_NO_LINE = "no line is offered for it"
# A disposition's figures and a holding's, as the comparison reads them.
_ROW_FIGURES = ("gain", "proceeds", "cost", "disallowed_amount", "permanently_disallowed")
_ROW_WORDS = {"gain": "gain", "proceeds": "proceeds", "cost": "cost",
              "disallowed_amount": "denial", "permanently_disallowed": "denial"}
# The groups of assignments named before the rest are counted.
_GROUPS_SHOWN = 3

# The console's short form of a line (lib/first_run, the `tjs run` step):
# its label, then the headline, which fits the narrowest terminal it is
# read at; where several accounts' names would not, the headline counts them
# and the next sentence names them.
_CONSOLE_LABEL = "Warning: Assignment delivery: "
_HEAD_WIDTH = 117


def _share() -> float:
    """A share counted alike by both pairings (a share pool's zero). Asked
    when used: `pool_qty_eps` loads the price modules on its first call,
    and importing the engine loads no project module (TJ-4069)."""
    return pool_qty_eps("")


def _walk(walker: Walker, reading: Optional[AssignReading], transactions: List[TaxTransaction],
          kw: Dict[str, Any]) -> Tuple[Dict[str, Any], _CanadaBooks, _CanadaRun]:
    """compute_gains of copies of the rows and keywords under `reading`
    (`walker`: engine/ca/taxrules `_AssignReplay`), silently (its lines and
    the marks of what it said are its own), with no traces: (the result, the
    books, the run)."""
    rules = walker(reading)
    opts = copy.deepcopy(kw)
    opts["trace"] = False
    # (the books' walk alone reads a call series another way, TJ-6246: not these)
    opts.pop("across_accounts", None)
    rows = copy.deepcopy(transactions)
    with once.nested(), contextlib.redirect_stderr(io.StringIO()), \
            contextlib.redirect_stdout(io.StringIO()):
        res = rules.compute_gains(rows, **opts)
    assert rules.kept is not None, "compute_gains finishes its walk (_finish)"
    return res, rules.kept[0], rules.kept[1]


def _converged(doc: Dict[str, Any]) -> bool:
    return (doc.get("summary") or {}).get("wash_solver_converged") is not False


def _first_sentence(text: str) -> str:
    """The first sentence of an engine's refusal, on one line."""
    one = " ".join(str(text).split())
    head = one.split(". ")[0].rstrip(".") or "the engine refused the rows"
    return head[0].upper() + head[1:]


def cannot_walk_line(why: str) -> str:
    """Text (h): the other reading's walk is refused (`why`, its first
    sentence) or does not converge."""
    return (f"{LINE_HEAD}read the other way the books cannot be built, {ASSIGNMENT_NOT_COMPARED}. "
            f"{why}. The figures are as booked ({RULE}).")


def reading_lines(walker: Walker, transactions: List[TaxTransaction], results: Dict[str, Any],
                  kw: Dict[str, Any], tax_date: str) -> List[str]:
    """The check's lines for the books `results` (CanadaTaxRules' of
    `transactions` and `kw`; `walker` walks them again: engine/ca/taxrules
    `_AssignReplay`): none when the taxable book holds no
    exercise or assignment of an option, warrant or right (both readings
    then pair nothing), or where the other reading gives the books' figures.
    Else one line per underlying whose figures differ (`_underlying_text`),
    or one that the other reading cannot be walked (text (h): a ValueError
    of its walk, a solver that does not converge). The books' walk is
    replayed (only then) for the pairs the books took, used only where it
    gives `results` again; else the line names no rows (text (g)). Silent
    while it runs: a line the engine's helpers say (the underlying's
    resolver) is the walk's, never the run's, and what it said is not marked
    said (`once.nested`: an assignment's contract size asked here is still
    the run's to say)."""
    with once.nested(), contextlib.redirect_stderr(io.StringIO()), \
            contextlib.redirect_stdout(io.StringIO()):
        return _lines(walker, transactions, results, kw, tax_date)


def _lines(walker: Walker, transactions: List[TaxTransaction], results: Dict[str, Any],
           kw: Dict[str, Any], tax_date: str) -> List[str]:
    """`reading_lines`' work: the reading by the strike in its own currency,
    and the one by the converted price where its pairs are others
    (`_SweptLedger.apart`), so what either says is said, once where both say
    the same."""
    if not any(t.action == "ASSIGN" and (is_option_symbol(t.symbol) or exercise_target(t))
               for t in transactions):
        return []
    said, refused, apart = _read(walker, swept, transactions, results, kw, tax_date)
    if apart:
        more, no, _ = _read(walker, booked_swept, transactions, results, kw, tax_date)
        for u, (head, text) in more.items():
            if u not in said:
                said[u] = head, text
            elif head != said[u][0]:
                said[u] = head, f"{said[u][1].removesuffix(_audit(u))} {_THIRD}{text}"
        refused = refused or no
    return refused + [LINE_HEAD + said[u][1] for u in sorted(said)]


def _read(walker: Walker, reading: AssignReading, transactions: List[TaxTransaction],
          results: Dict[str, Any], kw: Dict[str, Any], tax_date: str
          ) -> Tuple[Dict[str, Tuple[str, str]], List[str], bool]:
    """What the books read under `reading` give: ({underlying: (its
    figures, its text)}, the line that they cannot be built, whether the
    reading by the converted price is to be walked too)."""
    booked = reading is booked_swept
    try:
        other, o_books, o_run = _walk(walker, reading, transactions, kw)
    except ValueError as e:
        return {}, [cannot_walk_line(_first_sentence(str(e)))], not booked
    # Of the walk's books only its pairing is read (the rest let go before the
    # next walk: the check's peak memory).
    o_ledger = o_books.premium_ledger
    del o_books
    assert isinstance(o_ledger, _SweptLedger), "a reading's walk keeps its own ledger"
    apart = o_ledger.apart
    if not _converged(results):
        return {}, [], False    # (the run stops on the books' own: TJ-5615)
    if not _converged(other):
        return {}, [cannot_walk_line(
            "Read so, the superficial-loss solver does not converge")], apart
    # The project's year (`year_end`): a figure of another year is in no
    # report of the project (an earlier year's is that year's project's), so
    # not quoted (none known: every year).
    year = str(kw.get("year_end") or "")[:4] or None
    found = _Differences(results, other, tax_date, o_run, year)
    if not found.by_underlying:
        return {}, [], apart
    ledger: Optional[_AssignPremiumLedger] = None
    try:
        again, b_books, _b_run = _walk(walker, None, transactions, kw)
        if not _Differences(results, again, tax_date, o_run).by_underlying:
            ledger = b_books.premium_ledger
        del again, b_books, _b_run
    except ValueError:
        ledger = None
    words = _Words(transactions, o_ledger, o_run, ledger, *(
        (_WINDOW_BOOKED, _BY_CONVERTED) if booked else (_WINDOW_OWN, _BY_CONVERTED) if apart
        else (_WINDOW, _BY)))
    return {u: (_headline_in(u, "", found), _underlying_text(u, found, words))
            for u in found.by_underlying}, [], apart


class _Differences:
    """Where the other reading's document (`other`) differs from the books'
    (`books`): each disposition by (id, its n-th row of that id), its gain,
    proceeds, cost and denials to the cent (a cent off is fine); `inventory`
    and `inventory_year_end` by (symbol, account, short pool), units to the
    pool's zero and cost and deferred loss to the cent. A disposition one
    side books under another row than the other, with the same symbol, tax
    year and figures (two writes of a series, the one closed first read in
    another order), is one figure, not a difference. A disposition of a year
    other than `project_year` is in none of the project's reports (an
    earlier year's is that year's project's): not one.
    `by_underlying`: {underlying: [what differs]}, an option's or a
    warrant's through the other walk's resolver (`run._assign_underlying`)."""

    def __init__(self, books: Dict[str, Any], other: Dict[str, Any], tax_date: str,
                 run: _CanadaRun, project_year: Optional[str] = None) -> None:
        self.books, self.other, self.run = books, other, run
        self.date_key = "date" if tax_date == "trade" else "date_settle"
        self.project_year = project_year
        self._und: Dict[str, str] = {}
        self.by_underlying: Dict[str, List[Tuple[str, Any]]] = {}
        b_rows, o_rows = _rows_by_id(books), _rows_by_id(other)
        alike = self._alike(b_rows, o_rows)
        for k in list(b_rows) + [k for k in o_rows if k not in b_rows]:
            if k in alike:
                continue
            b, o = b_rows.get(k), o_rows.get(k)
            if self.outside(b or o or {}):
                continue
            if b is None or o is None or any(
                    M.cents_apart(b.get(f) or 0, o.get(f) or 0) > 1 for f in _ROW_FIGURES):
                sym = str((b or o or {}).get("symbol") or "")
                self.by_underlying.setdefault(self.underlying(sym), []).append(("row", (b, o)))
        for name in ("inventory", "inventory_year_end"):
            b_inv, o_inv = _holdings(books.get(name)), _holdings(other.get(name))
            for hk in list(b_inv) + [hk for hk in o_inv if hk not in b_inv]:
                b, o = b_inv.get(hk), o_inv.get(hk)
                if _holding_differs(hk[0], b, o):
                    self.by_underlying.setdefault(self.underlying(hk[0]), []).append(
                        (name, (b, o)))

    def _alike(self, b_rows: Dict[Tuple[str, int], Dict[str, Any]],
               o_rows: Dict[Tuple[str, int], Dict[str, Any]]) -> Set[Tuple[str, int]]:
        """The keys of the rows one side alone holds that the other side holds,
        figure for figure, under another key (each matched once)."""
        def figure(r: Dict[str, Any]) -> Tuple[str, ...]:
            return (str(r.get("symbol") or ""), self.year(r), *(_amt(r.get(f)) for f in _ROW_FIGURES))
        spare: Dict[Tuple[str, ...], List[Tuple[str, int]]] = {}
        for k in o_rows:
            if k not in b_rows:
                spare.setdefault(figure(o_rows[k]), []).append(k)
        out: Set[Tuple[str, int]] = set()
        for k in b_rows:
            ks = spare.get(figure(b_rows[k])) if k not in o_rows else None
            if ks:
                out.update((k, ks.pop(0)))
        return out

    def year(self, r: Dict[str, Any]) -> str:
        """A disposition's tax year (the project's tax date)."""
        return str(r.get(self.date_key) or r.get("date") or "")[:4]

    def outside(self, r: Dict[str, Any]) -> bool:
        """Is a disposition of a year other than the project's?"""
        return self.project_year is not None and self.year(r) != self.project_year

    def underlying(self, sym: str) -> str:
        """A symbol's underlying: a share's its own; an option's or a
        warrant's as the other walk resolves its rows."""
        if sym in self._und:
            return self._und[sym]
        out = sym
        rows = [t for t in self.run.all_txs if t.symbol == sym]
        if rows and (is_option_symbol(sym) or any(exercise_target(t) for t in rows)):
            first = next((t for t in rows if t.action == "ASSIGN"), rows[0])
            out = (self.run._assign_underlying(first) or exercise_target(first)
                   or parse_option_underlying(sym) or sym)
        elif is_option_symbol(sym):
            out = parse_option_underlying(sym) or sym
        self._und[sym] = out
        return out


def _rows_by_id(doc: Dict[str, Any]) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """A document's disposition rows by (id, the n-th row of that id)."""
    out: Dict[Tuple[str, int], Dict[str, Any]] = {}
    seen: Dict[str, int] = {}
    for r in doc.get("transactions") or ():
        if not isinstance(r, dict):
            continue
        k = str(r.get("id"))
        n = seen.get(k, 0)
        seen[k] = n + 1
        out[(k, n)] = r
    return out


def _holdings(rows: Any) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """Holding rows by (symbol, account, short pool)."""
    return {(str(r.get("symbol") or ""), str(r.get("account") or ""),
             str(r.get("short_pool") or "")): r
            for r in rows or () if isinstance(r, dict)}


def _holding_differs(sym: str, b: Optional[Dict[str, Any]], o: Optional[Dict[str, Any]]) -> bool:
    def qty(r: Optional[Dict[str, Any]]) -> float:
        return float((r or {}).get("qty") or 0.0)
    if abs(qty(b) - qty(o)) > pool_qty_eps(sym, qty(b), qty(o)):
        return True
    return any(M.cents_apart((b or {}).get(f) or 0, (o or {}).get(f) or 0) > 1
               for f in ("total_cost", "deferred_wash"))


def _amt(x: Any) -> str:
    """A figure as the engine's lines print it: to the cent, with thousands
    separators, never -0.00."""
    d = M.present(x if x is not None else 0, 2)
    return f"{(d if d != 0 else abs(d)):,.2f}"


def _figures(u: str, found: _Differences) -> List[Tuple[str, str, str]]:
    """What the headline and its second sentence quote for `u`, in order:
    each tax year (the project's tax date; the project's year alone)
    whose total of the underlying's and its options' gains differs; the cost
    of the shares held and of the options open (the inventory's sign); the
    same at the year's end; each (label, booked, the other way)."""
    out: List[Tuple[str, str, str]] = []
    years: Dict[str, List[Decimal]] = {}
    for i, doc in enumerate((found.books, found.other)):
        for r in doc.get("transactions") or ():
            if isinstance(r, dict) and found.underlying(str(r.get("symbol") or "")) == u:
                if found.outside(r):
                    continue
                y = found.year(r)
                years.setdefault(y, [Decimal(0), Decimal(0)])[i] += M.of(r.get("gain") or 0)
    for y in sorted(years):
        a, b = years[y]
        if M.cents_apart(a, b) > 1:
            out.append((f"{y} gains", _amt(a), _amt(b)))
    for name, words in (("inventory", ("cost held", "options open", "shares held", "contracts open")),
                        ("inventory_year_end", ("year-end cost", "year-end options",
                                                "year-end shares", "year-end contracts"))):
        for opt in (False, True):
            tot = []
            for doc in (found.books, found.other):
                rows = [r for r in doc.get(name) or () if isinstance(r, dict)
                        and found.underlying(str(r.get("symbol") or "")) == u
                        and (str(r.get("symbol") or "") != u) == opt]
                tot.append((M.exact_sum(M.of(r.get("total_cost") or 0) for r in rows),
                            sum(float(r.get("qty") or 0.0) for r in rows)))
            if M.cents_apart(tot[0][0], tot[1][0]) > 1:
                out.append((words[opt], _amt(tot[0][0]), _amt(tot[1][0])))
            elif abs(tot[0][1] - tot[1][1]) > pool_qty_eps(u, tot[0][1], tot[1][1]):
                out.append((words[2 + opt], fmt_qty(tot[0][1]), fmt_qty(tot[1][1])))
    return out


def _headline(u: str, accounts: Sequence[str], found: _Differences) -> str:
    """`<U> in <account>: <figure> <a> booked, <b> the other way.` and, where
    more differs, its second sentence. Several accounts: `in <a> and <b>`.
    Where that headline would not fit `_HEAD_WIDTH`: `in <n> accounts`, or
    `<U>:` alone, with `The assignments are in <a> and <b>.` after it."""
    named = _joined(list(accounts)) if accounts else "the books"
    whole = _headline_in(u, f" in {named}", found)
    if _fits(whole):
        return whole
    counted = _headline_in(u, f" in {len(accounts)} accounts", found)
    if len(accounts) < 2 or not _fits(counted):
        counted = _headline_in(u, "", found)
    head, _, rest = counted.partition(". ")
    return " ".join(p for p in (f"{head.rstrip('.')}.", f"The assignments are in {named}.", rest) if p)


def _fits(text: str) -> bool:
    """Does the headline of `text` (its first sentence) fit the console?"""
    return len(_CONSOLE_LABEL) + len(text.split(". ", 1)[0].rstrip(".")) + 1 <= _HEAD_WIDTH


def _headline_in(u: str, account: str, found: _Differences) -> str:
    """The headline and its second sentence, `account` (` in <a>`, or
    empty) after the underlying."""
    figs = _figures(u, found)
    if figs:
        label, a, b = figs[0]
        head = f"{u}{account}: {label} {a} booked, {b} the other way."
        rest = figs[1:]
        if rest:
            head += " Also " + "; ".join(f"{lb} {x} or {y}" for lb, x, y in rest) + "."
        return head
    # A sale both sides book first (its two figures); else one side's alone,
    # which the other books on other rows of the year (the years' totals are
    # the same: a grant-time write's premium on another write, TJ-3223).
    rows = [v for kind, v in found.by_underlying.get(u, ()) if kind == "row"]
    first = min(rows, key=lambda bo: (bo[0] is None or bo[1] is None,
                                      str((bo[0] or bo[1] or {}).get("date") or "")), default=None)
    if first is None:
        return f"{u}{account}: its figures differ read the other way."
    b, o = first
    field = next((f for f in _ROW_FIGURES if b is None or o is None
                  or M.cents_apart(b.get(f) or 0, o.get(f) or 0) > 1), "gain")
    sale = b or o or {}
    word = _ROW_WORDS[field]
    if b is None:
        figure = f"a sale's {word} booked on other rows, {_amt((o or {}).get(field))} the other way."
    elif o is None:
        figure = f"a sale's {word} {_amt(b.get(field))} booked, on other rows the other way."
    else:
        figure = f"a sale's {word} {_amt(b.get(field))} booked, {_amt(o.get(field))} the other way."
    return (f"{u}{account}: {figure} It is the sale of {fmt_qty(abs(float(sale.get('qty') or 0.0)))} "
            f"{sale.get('symbol') or u} on {str(sale.get('date') or '')[:10]}; the years' totals "
            f"and the cost held are the same both ways.")


class _Words:
    """What the words read of the two walks: the rows by id (the input row
    where it is one, for its `.tt` place), the assignments of the taxable
    book, the other reading's pairs, classes and carried rows (its ledger,
    `o_ledger`: engine/ca/assign_reading `_SweptLedger`) and the books' pairs (`ledger`:
    the books' walk replayed, None where it did not give their figures), and
    how the other reading (`window`) and the books (`by`) tell a delivery."""

    def __init__(self, transactions: List[TaxTransaction], o_ledger: Any,
                 o_run: _CanadaRun, ledger: Optional[_AssignPremiumLedger],
                 window: str = _WINDOW, by: str = _BY) -> None:
        self.window, self.by = window, by
        given = {t.id: t for t in transactions}
        self.rows = {t.id: given.get(t.id, t) for t in o_run.all_txs}
        self.run = o_run
        self.other = o_ledger
        self.books = ledger
        self.assignments = [t for t in o_run.transactions if t.action == "ASSIGN"
                            and (is_option_symbol(t.symbol) or exercise_target(t))]

    def pairs(self, ledger: Any, oid: Any) -> Dict[Any, float]:
        """{leg id: shares} an assignment's pairing gave it in `ledger`."""
        if ledger is None:
            return {}
        return {leg: float(ledger._pair_qty.get((oid, leg),
                                                abs(float(self.rows[leg].quantity or 0.0))
                                                if leg in self.rows else 0.0))
                for leg in ledger._pairs.get(oid, ())}

    def carried(self, o: TaxTransaction) -> List[TaxTransaction]:
        """The rows of `o`'s series the other reading reads before it."""
        moved = getattr(self.other, "carried", None) or {}
        return [self.rows[r] for r in moved if r in self.rows
                and self.rows[r].symbol == o.symbol and self.rows[r].account == o.account]


def _same(a: Dict[Any, float], b: Dict[Any, float]) -> bool:
    """Do two pairings give an assignment the same rows, each the same shares?"""
    return a.keys() == b.keys() and all(abs(a[k] - b[k]) <= _share() for k in a)


def _underlying_text(u: str, found: _Differences, words: _Words) -> str:
    """One underlying's line: the headline, the groups of assignments that
    read differently (`_group_sentences`, three at most, then how many more;
    those where neither reading finds a delivery after the others), what to
    check on the broker's statement for each (`_settle`), and `tjs audit
    <U>`."""
    mine = [o for o in words.assignments if found.underlying(o.symbol or "") == u
            or (words.run._assign_underlying(o) or "") == u]
    groups: Dict[Tuple[Any, ...], List[TaxTransaction]] = {}
    for o in mine:
        key = _group_key(o, words)
        if key is not None:
            groups.setdefault(key, []).append(o)
    accounts = sorted({o.account for ms in groups.values() for o in ms}) or sorted(
        {o.account for o in mine}) or sorted({t.account for t in words.run.transactions
                                              if t.symbol == u})
    parts = [_headline(u, accounts, found)]
    if words.books is None or not groups:
        parts.append("The check could not name the rows that differ.")
        parts.append(_statement_sentence(mine, words))
    else:
        # (A group where neither reading finds a delivery takes a slot no
        # group that finds one would: after them.)
        keys = sorted(groups, key=_group_order)
        settles: List[str] = []
        for key in keys[:_GROUPS_SHOWN]:
            said, settle = _group_sentences(key, groups[key], words)
            parts += said
            if settle not in settles:
                settles.append(settle)
        if len(keys) > _GROUPS_SHOWN:
            more = sum(len(groups[k]) for k in keys[_GROUPS_SHOWN:])
            parts.append(f"And {more} more assignment{'s' if more != 1 else ''}.")
        parts += settles
    return " ".join(p for p in parts if p) + _audit(u)


def _audit(u: str) -> str:
    """How an underlying's line ends."""
    return f" `tjs audit {u}` shows the rows ({RULE})."


def _group_order(key: Tuple[Any, ...]) -> Tuple[Any, ...]:
    """Groups by day, those where neither reading finds a delivery (`z`)
    after every other: they never take a slot a group that finds one would."""
    return (key[0] == "z", key[1], key[0])


def _short(o: TaxTransaction, found: Dict[Any, float]) -> bool:
    """Does the other reading take `o`'s premium whole on fewer shares than
    it delivers (`found`, none among them), never by proximity (a sized
    assignment with a strike: engine/ca/assign_reading `_SweptLedger`)?"""
    delivers = _assign_delivery_shares(o) or 0.0
    return (delivers > _share() and _SweptLedger._swept_option(o, delivers)
            and sum(found.values()) < delivers - _share())


def _pair_shape(b: Dict[Any, float], w: Dict[Any, float]) -> str:
    """(a) both pairings find rows, (b) the other reading alone, `n` the
    books alone, `z` neither."""
    return "a" if b and w else "b" if w else "n" if b else "z"


def _group_key(o: TaxTransaction, words: _Words) -> Optional[Tuple[Any, ...]]:
    """How an assignment reads under the two pairings, for grouping alike
    ones (None: alike under both: the same rows, each the same shares, no
    row carried, and the other reading's premium on all it delivers)."""
    b, w = words.pairs(words.books, o.id), words.pairs(words.other, o.id)
    carried = words.carried(o)
    if _same(b, w) and not carried and not _short(o, w):
        return None
    shape = "e" if carried else _pair_shape(b, w)
    return (shape, (o.date or "")[:10], bool(exercise_target(o)),
            tuple(sorted(map(str, b))), tuple(sorted(map(str, w))),
            tuple(sorted(str(t.id) for t in carried)))


def _group_sentences(key: Tuple[Any, ...], members: List[TaxTransaction],
                     words: _Words) -> Tuple[List[str], str]:
    """The sentences of one group of alike assignments and what to check on
    the broker's statement (`_settle`; "" where the rows answer it): (a)
    both find the shares, on other rows; (b) the books find
    no delivery; (c) fewer shares found than it delivers; (d) the other
    reading falls back to the nearest trade or a trade of the other
    direction; (e) rows of the series read between the delivery and the
    option row; (f) a warrant's or right's exercise; the other reading
    finding no delivery where the books do."""
    shape, day, exercise = key[0], key[1], key[2]
    subj = _subject(members, day, exercise)
    pron = "its" if len(members) == 1 else "their"
    prem = "cost" if exercise else "premium"
    b = _merged(words.pairs(words.books, o.id) for o in members)
    w = _merged(words.pairs(words.other, o.id) for o in members)
    other = words.other
    cls = {leg: other.cls.get((o.id, leg), "") for o in members
           for leg in words.pairs(other, o.id)} if isinstance(other, _SweptLedger) else {}
    delivers = sum(_assign_delivery_shares(o) or 0.0 for o in members)
    got = sum(w.values())
    short = bool(w) and any(_short(o, words.pairs(words.other, o.id)) for o in members)
    tail = (f", the whole {prem} on the {fmt_qty(got)} of {pron} {fmt_qty(delivers)} shares found"
            if short else "")
    said: List[str] = []
    event = "exercise" if exercise else "assignment"
    answered = False
    if shape == "e":
        delivered, asked, after = _series_days(members, b or w, day, words)
        verb = "is" if len(asked or after) == 1 else "are"
        if asked:
            said.append(f"{subj}: booked, {_series_rows(asked)} {verb} read after the {event}; "
                        f"the other way, before it.")
        else:
            # Every row the other reading reads first is dated after the
            # shares' delivery: the rows answer it (the books' order).
            answered = True
            said.append(f"{subj}: booked, {_series_rows(after)} {verb} read after the {event}; "
                        f"the other way, before it, though dated after {delivered}, the day "
                        f"{pron} shares were delivered.")
        shape = _pair_shape(b, w) if not _same(b, w) or short else ""
    if shape == "a":
        said.append(f"{subj}: booked, {pron} {prem} is on {_rows_text(b, words)}; the other "
                    f"way, {words.window}, on {_rows_text(w, words, cls)}, by shares{tail}.")
    elif shape == "b":
        said.append(f"{subj}: booked, no row is {pron} delivery by {words.by}, "
                    f"and {pron} {prem} goes to the next trade or into no gain; the "
                    f"other way, {words.window}, it is on {_rows_text(w, words, cls)}{tail}.")
    elif shape == "n":
        said.append(f"{subj}: booked, {pron} {prem} is on {_rows_text(b, words)}; the other "
                    f"way, {words.window}, no row is {pron} delivery and {pron} {prem} goes into no "
                    f"gain.")
    elif shape == "z":
        said.append(f"{subj}: booked, no row is {pron} delivery by {words.by}, "
                    f"and {pron} {prem} goes to the next trade or into no gain; the "
                    f"other way, {words.window}, no row is {pron} delivery either and {pron} {prem} "
                    f"goes into no gain.")
    if answered and not shape:
        return said, ""
    # (e) asked: the order, and the rows too where another shape remains.
    return said, _settle(members, words, exercise, b or w, day,
                         order=key[0] == "e" and not answered, rows=bool(shape))


def _series_days(members: List[TaxTransaction], delivery: Dict[Any, float], day: str,
                 words: _Words) -> Tuple[str, List[TaxTransaction], List[TaxTransaction]]:
    """The day the shares were delivered (the last of the rows that deliver
    them, `delivery`; none: the option row's `day`), and the rows of the
    series the other reading reads before the assignment: those of that day
    or before (a question the statement answers), those dated after it (the
    rows answer it: read after, as booked)."""
    days = [(words.rows[k].date or "")[:10] for k in delivery if k in words.rows]
    delivered = max(days) if days else day
    carried = [t for o in members for t in words.carried(o)]
    asked = [t for t in carried if (t.date or "")[:10] <= delivered]
    return delivered, asked, [t for t in carried if (t.date or "")[:10] > delivered]


def _merged(maps: Iterable[Dict[Any, float]]) -> Dict[Any, float]:
    out: Dict[Any, float] = {}
    for m in maps:
        for k, v in m.items():
            out[k] = out.get(k, 0.0) + v
    return out


def _subject(members: List[TaxTransaction], day: str, exercise: bool) -> str:
    """`ASSIGN <series> of <day>` (several: `A and B`), or for a warrant's
    or right's `The exercise of <units> <symbol> on <day>`."""
    if exercise:
        what = _joined([f"{fmt_qty(abs(float(o.quantity or 0.0)))} {o.symbol}" for o in members])
        return f"The exercise{'s' if len(members) > 1 else ''} of {what} on {day}"
    series = []
    for o in members:
        if o.symbol not in series:
            series.append(o.symbol)
    return f"ASSIGN {_joined(series)} of {day}"


def _joined(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _row_word(t: TaxTransaction) -> str:
    return "purchase" if float(t.quantity or 0.0) > 0 else "sale"


def _place(t: TaxTransaction) -> str:
    """A `.tt` row's place with its account folder (`margin/a.tt:6`): every
    account's file may have one name."""
    from taxjson.lib.tt_format import tt_row_place
    return tt_row_place(t, folder=True) or ""


def _rows_text(rows: Dict[Any, float], words: _Words, cls: Optional[Dict[Any, str]] = None) -> str:
    """The rows a pairing gave, by name: `the purchase of 150 on <day>`, `<n>
    of the purchase of ...` for a part, the time where another row of the
    underlying is alike, `(<file>:<line>)` for a `.tt` line, `, the nearest
    trade` or `, a trade of the other direction` for a row the other reading
    fell back to; several of one kind `the purchases of A and of B`."""
    cls = cls or {}
    named = sorted((words.rows[k] for k in rows if k in words.rows),
                   key=lambda t: (t.date or "", t.time or "", str(t.id)))
    if not named:
        return "no row"
    bits, plain = [], True
    for t in named:
        n = abs(float(t.quantity or 0.0))
        part = rows[t.id]
        alike = sum(1 for x in words.rows.values() if x.account == t.account
                    and x.symbol == t.symbol and x.action in ("BUYSELL", "ASSIGN")
                    and (x.date or "")[:10] == (t.date or "")[:10]
                    and abs(abs(float(x.quantity or 0.0)) - n) <= _share()
                    and _row_word(x) == _row_word(t)) > 1
        when = (t.date or "")[:10] + (f" {t.time}" if alike and t.time else "")
        place = _place(t)
        extra = (", the nearest trade" if cls.get(t.id) == "d"
                 else ", a trade of the other direction" if cls.get(t.id) == "e" else "")
        whole = abs(part - n) <= _share()
        plain = plain and whole and not extra
        bits.append((("" if whole else f"{fmt_qty(part)} of "), _row_word(t), fmt_qty(n), when,
                     f" ({place})" if place else "", extra))
    if plain and len(bits) > 1 and len({b[1] for b in bits}) == 1:
        return (f"the {bits[0][1]}s " + _joined([f"of {b[2]} on {b[3]}{b[4]}" for b in bits]))
    return _joined([f"{b[0]}the {b[1]} of {b[2]} on {b[3]}{b[4]}{b[5]}" for b in bits])


def _series_rows(rows: List[TaxTransaction]) -> str:
    """Rows of an option series by name: `the sale of 1 <series> on <day>`."""
    return _joined([f"the {_row_word(t)} of {fmt_qty(abs(float(t.quantity or 0.0)))} {t.symbol} on "
                    f"{(t.date or '')[:10]}" for t in rows])


def _settle(members: List[TaxTransaction], words: _Words, exercise: bool,
            delivery: Dict[Any, float], day: str, *, order: bool, rows: bool) -> str:
    """The sentence that ends a group: what to check on the broker's
    statement, `order` whether the rows of the series came before the
    assignment (the day its shares were delivered: `delivery`'s last), `rows`
    which trades delivered (or took) the shares; no line to write is offered
    (the module's docstring)."""
    asks = []
    if order:
        delivered, asked, _after = _series_days(members, delivery, day, words)
        what = f"that {_row_word(asked[0])}" if len(asked) == 1 else "those rows"
        asks.append(f"whether {what} came before the {'exercise' if exercise else 'assignment'}, "
                    f"whose shares were delivered on {delivered}")
    if rows or not order:
        asks.append(f"which trades {_moved(members)} the shares")
    return f"Check on the broker's statement {', and '.join(asks)}; {_NO_LINE}."


def _moved(members: List[TaxTransaction]) -> str:
    """`delivered` where each assignment buys the shares (a put assigned, a
    call or a warrant exercised: engine/assign `_assign_direction`), `took`
    where each sells them, else both."""
    ways: Dict[FrozenSet[Optional[int]], str] = {frozenset({1}): "delivered",
                                                 frozenset({-1}): "took"}
    return ways.get(frozenset(_assign_direction(o) for o in members), "delivered (or took)")


def _statement_sentence(members: List[TaxTransaction], words: _Words) -> str:
    """What to check where the check could not name the rows: the trades of
    each assignment on the broker's statement; no line to write is offered."""
    opts = [o for o in members if not exercise_target(o)]
    if not opts:
        return (f"Check on the broker's statement which trades {_moved(members)} the shares; "
                f"{_NO_LINE}.")
    from taxjson.lib.option_symbols import parse_option_strike
    days = sorted({(o.date or "")[:10] for o in opts})
    shares = sum(_assign_delivery_shares(o) or 0.0 for o in opts)
    strikes = sorted({parse_option_strike(o.symbol) or 0.0 for o in opts})
    return (f"Check on the broker's statement which trades {_moved(opts)} the shares of "
            f"the assignment{'s' if len(opts) > 1 else ''} of {_joined(days)} "
            f"({fmt_qty(shares)} shares at {_joined([fmt_qty(k) for k in strikes])}); "
            f"{_NO_LINE}.")
