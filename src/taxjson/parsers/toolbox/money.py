"""A trade row's money identities, the one copy every parser checks a row
with (step 5, TJ-2322): `money_close`, whether a stated amount is the one
its quantity and price imply (each parser keeps its own tolerances: they
follow what the broker writes), its band `money_tolerance`, and
`implied_commission_bounds`, how large
a commission a row's money may imply before a column is taken as wrong or
shifted. The message stays each parser's: it names that broker's columns.

A commission refunded later (backlog TJ-5689: RBC's and Questrade's trade
rebates under a cash activity) has one rule and one booking here too:
`plan_refunds`, an account's refund rows against its trade rows, each
counted as the books count it; `refunded_trade`, the one trade a refund row
names, or why none; and
`fold_commission_refund`, the refund netted into that trade's row (tax-logic
CA-ACB-COMMREFUND / US-BASIS-COMMREFUND; Interactive Brokers' Commission
Adjustments fold the same way, lib/brokerages/ib_extractor). Which rows are
refunds is each parser's own rule (its codes and descriptions)."""
from typing import (Any, Callable, Dict, Hashable, Iterable, List, NamedTuple, Optional,
                    Sequence, Tuple)

from taxjson.model import money as M
from taxjson.model.evidence import add_commission_refund, commission_refund
from taxjson.parsers.toolbox.errors import BrokerageParseError
from taxjson.rules.country import CANADA, USA


def money_tolerance(*, abs_tol: float, rel_tol: float, scale: float,
                    additive: bool = False) -> float:
    """The band an amount may be off by: `abs_tol` or `rel_tol` of `scale`,
    whichever is larger, or their sum when `additive`. `money_close`'s, and
    a check's that bounds a gap on one side (generic's commission fit)."""
    return abs_tol + rel_tol * scale if additive else max(abs_tol, rel_tol * scale)


def money_close(stated: float, expected: float, *, abs_tol: float,
                rel_tol: float, additive: bool = False,
                scale: Optional[float] = None) -> bool:
    """Whether |stated| is |expected| within tolerance: `abs_tol` or
    `rel_tol` of `scale` (the larger of the two amounts by default),
    whichever is larger, or their sum when `additive` (Kraken's slack and
    half a percent). A NaN is never close: the row is refused (the checks
    it replaced, `diff > tol`, let one through; the strict cell parsers
    refuse a NaN cell before it gets here)."""
    a, b = abs(stated), abs(expected)
    s = max(a, b) if scale is None else scale
    return abs(a - b) <= money_tolerance(abs_tol=abs_tol, rel_tol=rel_tol,
                                         scale=s, additive=additive)


def implied_commission_bounds(gross: float, qty: float, *,
                              is_option: bool) -> Tuple[float, float]:
    """The commission a trade row's net amount may imply over its gross
    (|qty| x price x contract size): from a rebate of 5 cents plus half a
    percent up to 250 (an option's: 3 a contract when that is more) plus 5%
    (RBC Direct's and Webull's rows)."""
    low = -(0.05 + 0.005 * gross)
    high = max(250.0, 3.0 * abs(qty) if is_option else 0.0) + 0.05 * gross
    return low, high


# Half a cent: a refund is at most the commission it refunds, to the cent.
_REFUND_SLACK = 0.005
# What to do with a commission refund no one trade took, said once per
# export (base `say_unbooked_advice`): never income, never a deposit. Its
# cash is in the file's cash events already (a credit), so the line that
# books it moves none: an ADJUST of minus the refund (the run refuses one of
# another amount, sign or currency: lib/booked_rows `misbooked_refunds`). Its
# date is the day the books order the trade on, which is each country's own
# (the words by the project's country, as a parser's other notes; None: no
# country given): Canada's walk orders and converts a purchase on its
# settlement date whatever `tax_date` is, so a line dated the trade date met
# no holding and was a gain; the US walk orders it on its trade date, and
# spreads an ADJUST over the lots open then. A sale's has no line that gives
# the netted figure in every case, and the advice says so (backlog TJ-5689).
_REFUND_LINE = (
    "book a commission refund the export ties to no one trade as a "
    "commission adjustment on the trade it refunds: an ADJUST line of "
    "that trade's symbol with the refund as a negative amount, in the "
    "refund's currency (`ADJUST <date> <time> <SYMBOL> <CUR> -<refund>`). ")
_REFUND_CASH = (
    "It is no income and no deposit; its cash is in the account's cash "
    "events already, so add no CASHMOVE line for it. `tjs fees` still "
    "counts that trade's commission in full: a refund booked by hand is "
    "in the cost, not in that report.")
REFUND_ADVICE: Dict[Optional[str], str] = {
    CANADA: _REFUND_LINE + (
        "For a purchase, date it the purchase's settlement date (not its "
        "trade date, not the rebate's day), at a time after the purchase's: "
        "the books order and convert a purchase on its settlement date, "
        "whatever tax_date is, so the purchase then costs less by the "
        "refund at its own day's rate, the figure a refund netted into its "
        "trade gives. For a sale, date it before the sale's settlement "
        "date: the position's cost is lower by it at that day's rate, which "
        "is the netted figure only where the sale empties the position and "
        "the two days' rates are one. ") + _REFUND_CASH,
    USA: _REFUND_LINE + (
        "For a purchase, date it the purchase's trade date (not the "
        "rebate's day), at a time after the purchase's: the books order a "
        "purchase on its trade date, whatever tax_date is. The refund then "
        "lowers the basis of every lot of the security open at that time, "
        "by its shares: the figure a refund netted into its trade gives "
        "only where that purchase's is the one lot open. For a sale, date "
        "it before the sale's trade date: the open lots' basis is lower by "
        "it, which is the netted figure only where the sale closes every "
        "lot. ") + _REFUND_CASH,
    None: _REFUND_LINE + (
        "For a purchase, date it the day the project's books order the "
        "purchase on, at a time after the purchase's (never the rebate's "
        "day): `tjs run` says here which day that is in the project's "
        "country. For a sale, date it before the day the books order the "
        "sale on. ")
    + _REFUND_CASH,
}


def refund_advice(country: Optional[str]) -> str:
    """`REFUND_ADVICE` for the project's `country` (the parser's: `canada`,
    `usa`, or None when it runs without one)."""
    return REFUND_ADVICE.get(country, REFUND_ADVICE[None])


class RefundPlanRow(NamedTuple):
    """A refund row or a trade row of an account's exports, as
    `plan_refunds` reads it. `key`: the parser's handle on the row; `file`:
    its export; `account`: its broker account ('' when the export states
    none); `named`: the listing its Symbol cell names in its currency (''
    for none); `day`: its date; `ident`: the rest of its content, what two
    downloads of one broker row share. A trade has `listing` too, the one
    it is booked on, and `built`, what else the booked row's id holds (None
    for a copy the parser itself drops as another export's row); a refund
    has `amount`, its cash. `currency`: the currency of a refund's cash, or
    of a trade's commission; `where`: the row as a message names it (its
    export and line). `other`: '' for a purchase or a sale, whose commission
    a refund is netted into; for any other row that books shares or carries
    a commission (an assignment's or an exercise's leg, a reinvested
    dividend, a transfer, a split), what it is: such a row counts as a
    trade of its listing and takes no refund. `doubt`: '' for a purchase
    or a sale a refund may be netted into; for one booked from a row that
    files it where no trade is filed (a Questrade Buy under a cash Activity
    Type), what it is: it counts as a trade and takes no refund
    (TJ-5944)."""
    key: Hashable
    file: Hashable
    account: str
    named: str
    day: str
    ident: Tuple
    listing: str = ""
    built: Any = ()
    amount: float = 0.0
    currency: str = ""
    where: str = ""
    other: str = ""
    doubt: str = ""


def _booked_rows(rows: Sequence[RefundPlanRow], only: str) -> List[List[RefundPlanRow]]:
    """`rows` as the books count them, each with its copies: copy i of one
    listing, day, broker account, content and id in each export that has
    one is ONE row (the run's cross-file de-duplication keeps one of the
    rows of one id), and a copy the parser drops is its kept row's. A row
    that states no account is of the one account the exports name (`only`).
    Keyed on the listing a row is booked on, never on its cell's spelling
    or its case (the books spell a listing in capitals, and RBC's overlap
    plan matches SAMPLQ and samplq): copies two downloads spell two ways
    stay one row (TJ-5689)."""
    by: Dict[Tuple, Dict[Hashable, List[RefundPlanRow]]] = {}
    kept: Dict[Tuple, Tuple] = {}
    for r in sorted(rows, key=lambda r: r.built is None):
        base = ((r.listing or r.named).upper(), r.day, r.account or only, r.ident)
        k = kept.setdefault(base, base + (r.built,)) if r.built is None else base + (r.built,)
        kept.setdefault(base, k)
        by.setdefault(k, {}).setdefault(r.file, []).append(r)
    return [[v[i] for v in per.values() if i < len(v)]
            for per in by.values() for i in range(max(map(len, per.values())))]


def _split_copies(groups: Sequence[List[RefundPlanRow]], only: str) -> Dict[int, str]:
    """{the id of a refund's list of copies (a row of `_booked_rows`): why it
    may be another refund's copy}. Refund rows alike (one broker account,
    security, day, amount and currency) that are not copies of one row are
    several refunds where one export holds them all: rows of one download.
    Where none does, two downloads may write one refund two ways (a blank
    Settlement Date in one, another time of day), and netting each would
    net it twice: every one is left UNBOOKED (the review of
    TJ-5689)."""
    alike: Dict[Tuple, List[List[RefundPlanRow]]] = {}
    for g in groups:
        r = g[0]
        alike.setdefault((r.account or only, r.named.upper(), r.day,
                          M.shown(r.amount, 2), r.currency.upper()), []).append(g)
    out: Dict[int, str] = {}
    for same in alike.values():
        files = [c.file for g in same for c in g]
        if len(same) > 1 and max(map(files.count, files)) < len(same):
            why = (f"{len(same)} refund rows of its day, amount, currency and security "
                   f"are in exports none of which holds them all "
                   f"({', '.join(g[0].where for g in same)}): they may be one refund "
                   f"that two downloads write two ways, and nothing says so")
            out.update((id(g), why) for g in same)
    return out


def plan_refunds(refunds: Sequence[RefundPlanRow], trades: Sequence[RefundPlanRow],
                 commission: Callable[[Hashable], float],
                 named_accounts: Iterable[str] = ()
                 ) -> Tuple[Dict[Hashable, List[Tuple[str, float]]],
                            Dict[Hashable, Hashable], Dict[Hashable, str]]:
    """The commission refunds of one account's exports against its trades,
    the plan RBC and Questrade share (backlog TJ-5689): ({a trade row's key:
    the (day, amount) of each refund booked against it}, {a booked refund
    row's key: its trade's key}, {any other refund row's key: why no trade
    took it}). Every row is counted as the books count it (`_booked_rows`),
    and a refund is booked once, on every copy of its trade: the copies
    stay one row for the run's cross-file de-duplication. A refund's
    security is the listing its cell names, and every listing a trade whose
    cell names that listing is booked on; its trades are ALL the rows of
    that security in its broker account dated on or before it that book
    shares or carry a commission (`trades`: the purchases and sales, and
    every `other` row), a row that states no account counting for every
    account. `refunded_trade` takes it from there: the one trade, never one
    of several, and never one in doubt (`_refund_doubt`). A refund that
    states no account where the exports name several is no one's; the
    accounts the exports name are the rows' own and `named_accounts`, those
    of every other row of the exports (a deposit's, a dividend's). Refund
    rows alike that no one export holds together are booked by none
    (`_split_copies`).
    `commission(key)`: the commission the builder books for a purchase or a
    sale; refunds go in date order, each held against what the earlier ones
    left."""
    accounts = ({a for a in named_accounts if a}
                | {r.account for r in (*refunds, *trades) if r.account})
    only = next(iter(accounts)) if len(accounts) == 1 else ""
    booked_trades = _booked_rows(trades, only)
    groups = sorted(_booked_rows(refunds, only), key=lambda g: g[0].day)
    apart = _split_copies(groups, only)
    left: Dict[int, float] = {}
    folds: Dict[Hashable, List[Tuple[str, float]]] = {}
    booked: Dict[Hashable, Hashable] = {}
    unmatched: Dict[Hashable, str] = {}
    for group in groups:
        r = group[0]
        acct, named = r.account or only, r.named.upper()
        security = {named} | {t[0].listing.upper() for t in booked_trades
                              if any(c.named.upper() == named for c in t)}
        cands = [t for t in booked_trades
                 if named and t[0].listing.upper() in security and t[0].day <= r.day
                 and (t[0].account or only) in (acct, "")]
        doubt = apart.get(id(group)) or _refund_doubt(
            r, named, [t[0] for t in cands], len(accounts))
        for t in cands:
            if not doubt and id(t) not in left:
                left[id(t)] = commission(t[0].key)
        hit, why = refunded_trade(
            r.amount, named, [(i, left.get(id(t), 0.0)) for i, t in enumerate(cands)],
            doubt)
        if accounts and not acct:
            hit, why = None, (f"its export has no Account column and the account's "
                              f"other exports name {len(accounts)} broker accounts: "
                              f"the row does not say whose trade it refunds")
        if hit is None:
            unmatched.update((c.key, why) for c in group)
            continue
        trade = cands[hit]
        left[id(trade)] = M.units(left[id(trade)] - r.amount, 10)
        for c in trade:
            folds.setdefault(c.key, []).append((r.day, r.amount))
        booked.update((c.key, trade[0].key) for c in group)
    return folds, booked, unmatched


def _refund_doubt(r: RefundPlanRow, symbol: str, cands: Sequence[RefundPlanRow],
                  accounts: int) -> str:
    """Why none of `cands`, the rows that count as trades for the refund `r`
    of `symbol` (`plan_refunds`), is taken for sure; '' when each is a
    purchase or a sale that says whose it is and a lone one was charged its
    commission in the refund's currency. Any doubt leaves the refund
    UNBOOKED (the review of TJ-5689): a row of an export with no
    Account column, where the account's exports name `accounts` (more than
    one) broker accounts, may be any account's, or another copy of a row
    the plan counts (taken, the purchase was booked twice, once with the
    refund and once without); a row that is no purchase or sale books
    shares or a commission the refund could be of; a lone purchase or sale
    the parser files in doubt (`RefundPlanRow.doubt`) takes none; a refund
    paid in another currency is not that commission's."""
    stray = [t for t in cands if accounts > 1 and not t.account]
    if stray:
        return (f"a trade of {symbol} on or before its date is in an export with no "
                f"Account column ({stray[0].where}) and the account's other exports "
                f"name {accounts} broker accounts: nothing says whose trade that is")
    others = [t for t in cands if t.other]
    if others and len(cands) == 1:
        return (f"the one row of {symbol} on or before its date that books shares or "
                f"a commission is no purchase or sale ({others[0].where}, "
                f"{others[0].other}): no refund is netted into such a row")
    if others:
        return (f"{len(cands)} rows of {symbol} on or before its date book shares or "
                f"a commission, and any could be the one it refunds ({len(others)} of "
                f"them no purchase or sale: {others[0].where}, {others[0].other})")
    if len(cands) == 1 and cands[0].doubt:
        return (f"the one trade of {symbol} on or before its date is {cands[0].doubt} "
                f"({cands[0].where}): no refund is netted into such a trade")
    if len(cands) == 1 and cands[0].currency.upper() != r.currency.upper():
        return (f"it is paid in {r.currency or 'no stated currency'} and the one trade "
                f"of {symbol} it could refund was charged its commission in "
                f"{cands[0].currency or 'no stated currency'}")
    return ""


def refunded_trade(amount: float, symbol: str, trades: Sequence[Tuple[Hashable, float]],
                   doubt: str = "") -> Tuple[Optional[Hashable], str]:
    """(the one trade a commission refund is booked against, '') or (None,
    why there is none), the rule RBC and Questrade share (backlog TJ-5689).
    `amount`: the cash the row refunds; `symbol`: the security its row
    names, as the books spell it ('' for none); `trades`: (the trade's key,
    the commission it has left) for each trade of that security and broker
    account in the account's exports dated on or before the refund, a row
    in two overlapping downloads once (`plan_refunds`); `doubt`: why none
    of them is taken for sure ('' for none: `_refund_doubt`). The row
    identifies its trade when it names
    a security, that security has exactly one such trade, nothing is in
    doubt, and the refund
    is no more than the commission that trade has left. An amount alone
    never does: two trades at a broker's flat commission are the rule, not
    the exception. Nothing is guessed: none or several is no trade."""
    if amount < _REFUND_SLACK:
        return None, "it takes money back (a refund is cash received)"
    if not symbol:
        return None, ("its row names no security, and an amount alone does "
                      "not say which trade it refunds")
    if not trades:
        return None, (f"the account's exports hold no trade of {symbol} in "
                      f"its broker account on or before its date")
    if doubt:
        return None, doubt
    if len(trades) > 1:
        return None, (f"{len(trades)} trades of {symbol} on or before its "
                      f"date could be the one it refunds")
    key, left = trades[0]
    if amount > left + _REFUND_SLACK:
        return None, (f"it is more than the commission the one trade of "
                      f"{symbol} it could refund has left "
                      f"({M.shown(max(left, 0.0), 2):.2f})")
    return key, ""


def fold_commission_refund(tx: Dict[str, Any], amount: float, day: str, *,
                           field: str = "fee", where: str = "") -> None:
    """Net a commission refund (`amount`, cash received on `day`) into the
    trade row it refunds: the commission (`field`: the row's `fee`, or
    Questrade's `commission`) falls, a purchase costs less and a sale
    brings in more (tax-logic CA-ACB-COMMREFUND / US-BASIS-COMMREFUND), and
    the refund goes on the row's `commission_refunds` (model/evidence): the
    cost is net of it, and the FX-on-cash ledger walks the commission paid
    in full on the trade's date and the refund on its own. A refund larger
    than the commission the row books is refused (`where` names the row):
    the plan that chose the trade held the refund against the commission
    it expected the builder to book (`refunded_trade`), and a difference
    is a parser fault, never a negative commission booked quietly."""
    paid = tx.get(field) or 0.0
    if amount > paid + _REFUND_SLACK:
        raise BrokerageParseError(
            f"{where}: a commission refund of {M.shown(amount, 2):.2f} dated "
            f"{day} was planned against this trade, whose commission is "
            f"{M.shown(paid, 2):.2f} — refusing to book a negative "
            f"commission (a parser fault: please report it). Until it is "
            f"fixed, delete the refund's row from the export and book the "
            f"refund in a .tt file.")
    tx[field] = M.units(paid - amount, 10)
    sign = -1.0 if (tx.get("quantity") or 0.0) > 0 else 1.0
    tx["net_amount"] = M.units(tx["net_amount"] + sign * amount, 10)
    tx["commission_refunds"] = add_commission_refund(
        tx.get("commission_refunds"), commission_refund(day, amount))
