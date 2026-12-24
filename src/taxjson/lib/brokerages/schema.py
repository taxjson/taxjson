"""The normalized-transaction schema, as one declarative table.

Until now the conventions parsers must follow (sign rules, field presence,
SPLIT ratio-in-quantity, symbol_new spelling) lived in scattered comments
and in taxjson_generate_parser's LLM prompt — which had already drifted
from the code. This module is the single source of truth:

  * `SCHEMA` / `KNOWN_ACTIONS` — the per-action field table.
  * `validate_transactions()` — pure validator; taxjson-brokerage runs it
    on every parse (warnings by default, errors fatal under --strict).
  * `render_schema_prompt()` — the schema block taxjson-generate-parser
    embeds in its LLM prompt, generated from the same table so docs,
    scaffolding, and enforcement cannot diverge again.

Convention notes encoded here (the "why" behind the checks):
  * Trade rows (BUYSELL/ASSIGN): `net_amount` is POSITIVE; the trade's
    direction lives in the SIGN OF `quantity` (+buy/-sell). A sell may
    net negative (commission larger than the gross of a penny close).
  * Income rows (DIVIDEND/TAX/INTEREST/...): sign-preserving. Brokers
    (IB especially) post re-characterizations as a negative reversal row
    plus a corrected row; the negatives must flow through so the pair
    nets out. A negative income amount is therefore NOT an error.
  * SPLIT: `quantity` holds the RATIO (2.0 = 2-for-1), not a share
    count; `symbol_new` empty means a plain split, a different symbol
    means a rename/migration. The canonical plain-split spelling is
    `symbol_new=''`; `symbol_new == symbol` is a tolerated legacy
    spelling (IB emits it) that every consumer normalizes via
    `corporate_timeline.normalize_symbol_new` — it is flagged only in
    lint mode, since warning on every IB split would be pure noise.
  * ADJUST: signed ACB delta in `net_amount` (negative = reduction,
    e.g. return of capital).
  * FEE: `net_amount` POSITIVE = charged, NEGATIVE = a refund or
    rebate — the sign IB, Questrade, RBC, the .tt FEE line, tjs
    fx-cash and the fees report use (a broker's cash sign is the
    opposite: flip it, as TAX is flipped). Audit S065-10.
  * date/date_settle: `YYYY-MM-DD`. `date_settle` is the settlement
    date; equities follow the era-aware T+2 (pre-2024-05-28 US /
    05-27 CA) → T+1 rule, options T+1 — see
    `BaseBrokerage.equity_settlement_date` / `settlement_date_t1`.
    Crypto and other round-the-clock assets settle on the TRADE date
    (date_settle = date): a T+1 helper moved a Dec-31 crypto sale into
    the next tax year (audit S065-13).
"""

import math
import re
from datetime import date as _date
from typing import Any, Dict, List, Tuple

from taxjson.lib.tx_load import validate_staking_reward
from taxjson.lib.option_symbols import is_option_symbol
from taxjson.parsers.toolbox.masking import mask_id
# The books' zero for a traded quantity (`taxjson.parsers.toolbox.assets`,
# PLAN step 14), re-exported here.
from taxjson.parsers.toolbox.assets import QTY_ZERO as QTY_ZERO
from taxjson.lib.futures_prefixes import FUTURES_PREFIXES
from taxjson.model import money as M

# Actions a parser may emit. (DISALLOW is engine-internal and OPENING_BALANCE
# comes from .tt starting-position files, but both are legal in a transaction
# stream a validator may see.)
KNOWN_ACTIONS = frozenset({
    'BUYSELL', 'ASSIGN', 'SPLIT', 'DIVIDEND', 'DIVIDEND_IN_LIEU', 'TAX',
    'INTEREST', 'FEE', 'TRANSFER', 'ADJUST', 'OPENING_BALANCE', 'DISALLOW',
})

# Per-action field table: which fields MUST be present-and-meaningful and
# which are conventional extras. Everything else on TaxTransaction (time,
# account, description, type, id, ...) is universally optional.
SCHEMA: Dict[str, Dict[str, Tuple[str, ...]]] = {
    'BUYSELL':          {'required': ('date', 'symbol', 'quantity', 'currency', 'net_amount'),
                         'optional': ('price', 'commission', 'fee', 'date_settle', 'gross_amount',
                                      'multiplier')},
    'ASSIGN':           {'required': ('date', 'symbol', 'quantity', 'currency'),
                         'optional': ('price', 'net_amount', 'date_settle')},
    'SPLIT':            {'required': ('date', 'symbol', 'quantity'),
                         'optional': ('symbol_new',)},
    'DIVIDEND':         {'required': ('date', 'symbol', 'currency', 'net_amount'),
                         'optional': ('gross_amount', 'quantity', 'price', 'type',
                                      'staking_reward')},
    'DIVIDEND_IN_LIEU': {'required': ('date', 'symbol', 'currency', 'net_amount'),
                         'optional': ('gross_amount', 'quantity', 'price', 'type')},
    'TAX':              {'required': ('date', 'currency', 'net_amount'),
                         'optional': ('symbol', 'type')},
    'INTEREST':         {'required': ('date', 'currency', 'net_amount'),
                         'optional': ('symbol', 'type')},
    'FEE':              {'required': ('date', 'currency', 'net_amount'),
                         'optional': ('symbol', 'type')},
    'TRANSFER':         {'required': ('date', 'symbol', 'quantity'),
                         'optional': ('currency', 'net_amount')},
    'ADJUST':           {'required': ('date', 'symbol', 'net_amount'),
                         'optional': ('currency', 'type')},
    'OPENING_BALANCE':  {'required': ('date', 'symbol', 'quantity'),
                         'optional': ('currency', 'net_amount')},
    'DISALLOW':         {'required': ('date', 'symbol', 'net_amount'),
                         'optional': ()},
}

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

# The money and unit fields the checks below do arithmetic on: each
# must be a finite number when given. A NaN fails every comparison, so
# a NaN quantity passed the zero-trade and notional checks and was
# reported as clean output (backlog TJ-0522).
_NUMERIC_FIELDS = ('quantity', 'price', 'proceeds', 'commission', 'fee',
                   'net_amount', 'gross_amount', 'multiplier')


def _not_a_real_date(v: Any) -> bool:
    """True for a YYYY-MM-DD string that is no calendar day
    (2025-02-30, 2025-13-01): the pattern alone passed it (TJ-0522)."""
    try:
        _date.fromisoformat(str(v))
    except ValueError:
        return True
    return False


def _bad_number(v: Any) -> str:
    """'' for a finite number (or an absent value), else what it is:
    "not a number" or "not finite" (NaN, inf)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ''
    if isinstance(v, bool):
        return 'not a number'
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 'not a number'
    return '' if math.isfinite(f) else 'not finite'
# Market suffixes the toolkit understands: the market data's one venue
# table (lib/markets_data; .VN was Canadian to the parsers but "unknown" here
# — audit A2-1077). Bare symbols (no dot) are legitimate crypto assets
# and are not suffix-checked.
from taxjson.lib.markets_data import known_suffixes as _known_sfx  # noqa: E402
KNOWN_SUFFIXES = _known_sfx()

# The least a broker's row is booked with (QTY_ZERO, the toolbox's since PLAN
# step 14, imported above): an export's BUYSELL under it is a parse artefact,
# with no direction, and refused. A `.tt` line's is what the person wrote,
# judged by its security's own zero (lib/pool_eps `pool_qty_eps`: a millionth
# of a share, float noise of a coin): at or under it the .tt reader refuses
# the line; over it, a coin's fill, the line is passed on as written and said
# (`dust_words`, backlog TJ-6007), the run naming on the console what the
# country's engine does with it (pipeline/diagnostics `dust_fate`).
_QTY_EPS = QTY_ZERO
# What is said of such a `.tt` line (lib/tt_format `_check_dust_trade`, the
# row check here), and how the run finds it in the .tt stage's .diag.
DUST_RE = re.compile(r"a trade of (?P<units>\S+) units of (?P<symbol>\S+), under "
                     r"\S+ units \(the least a broker's row is booked with\)")


def dust_words(qty: float, symbol: str) -> str:
    """What is said of a trade of `qty` units of `symbol` over its own
    zero and under QTY_ZERO (backlog TJ-6007)."""
    return (f"a trade of {abs(qty):g} units of {symbol}, under {QTY_ZERO:g} "
            f"units (the least a broker's row is booked with) — check the "
            f"quantity")


def no_direction(qty: float, symbol: str) -> bool:
    """A trade quantity at or under its security's own zero (lib/pool_eps
    `pool_qty_eps`): none, for the books, and so no direction."""
    from taxjson.lib.pool_eps import pool_qty_eps
    return abs(qty) <= pool_qty_eps(symbol, abs(qty))


_MONEY_EPS = 0.005
_PRICE_ZERO = 1e-9      # (lib/tt_format PRICE_ZERO: one figure)


# Leading tag of a WARNING the caller must put on the console (the run's
# ATTENTION channel, `warning: ATTENTION:`), not only in the .sum: a
# notional gap on a row whose multiplier the parser did not declare is
# either a reinvestment priced in another currency (Questrade/RBC
# `REINV@U$` on a CAD row) or wrong money booked with rc 0 (a 10x
# Proceeds on Webull/RBC) — audit S065-12, owner decision: ATTENTION,
# not an error (the futures guess of 1 or 100 made it unfit for one).
ATTENTION_TAG = "ATTENTION: "


def _masked_id(raw: Any) -> str:
    return mask_id(raw)


def _who(tx: Dict[str, Any], i: int) -> str:
    """The row as the user can find it: its source file and line when
    the parser gave them (`line`: backlog TJ-0124), else the file and
    (masked) row id, else its place in the parsed list."""
    what = (f"{tx.get('action') or '?'} "
            f"{str(tx.get('symbol') or '').strip() or '(no symbol)'} "
            f"{tx.get('date') or '?'}")
    src = str(tx.get('source') or '').strip()
    if not src:
        return f"tx[{i}] {what}"
    if tx.get('line'):
        return f"{src} line {tx['line']}: {what}"
    rid = _masked_id(tx.get('id'))
    return f"{src}{f' (row id {rid})' if rid else ''}: {what}"


def _negative_price(tx: Dict[str, Any], i: int, sym: str,
                    price: float) -> List[str]:
    """The error of a trade row whose price is below 0 on anything but a
    plain future ([] otherwise). A futures price can be negative (WTI,
    April 2020; a calendar spread): booked correctly, so not an error
    there (audit S053-13), whichever futures prefix the symbol carries
    (F:, / or \\, A2-1087/A2-1089). A plain future only, the .tt reader's
    rule (lib/tt_format _refuse_negative_price): an option on a future
    has a premium, never below 0, and nothing defines such a row's money;
    by the prefix alone it passed (backlog TJ-5261). A price within
    `_PRICE_ZERO` of 0 is 0 (a computed price's float noise), the
    reader's figure too (lib/tt_format PRICE_ZERO)."""
    if not price < -_PRICE_ZERO or (sym.startswith(FUTURES_PREFIXES)
                                    and not is_option_symbol(sym)):
        return []
    return [f"{_who(tx, i)}: negative price {price}: only a futures "
            f"contract (an F: or / symbol, not an option on one) trades "
            f"below 0 — correct the row in the export, or enter it as a "
            f".tt line and delete the row."]


def _dust_trade(tx: Dict[str, Any], i: int, qty: float, errors: List[str],
                warnings: List[str]) -> None:
    """A BUYSELL under QTY_ZERO units (backlog TJ-6007). A `.tt` line's
    over its security's own zero (`no_direction`) is an ATTENTION warning
    (`dust_words`), as the .tt reader says it (lib/tt_format
    `_check_dust_trade`), so the sort stage's check of the merged rows
    never calls a line the books hold unbookable. An export's row, or a
    line at or under that zero, is an error."""
    sym = str(tx.get('symbol') or '')
    if (str(tx.get('source') or '').lower().endswith('.tt')
            and not no_direction(qty, sym)):
        warnings.append(f"{ATTENTION_TAG}{_who(tx, i)}: {dust_words(qty, sym)}")
        return
    errors.append(
        f"{_who(tx, i)}: a trade of quantity 0 (under "
        f"{QTY_ZERO:g} units) — it has no direction (buy or "
        f"sell is the quantity's sign) and cannot be booked; "
        f"this account's files are not booked until it is "
        f"fixed. Correct the row in the export, or remove "
        f"it and enter the trade via a .tt file (and report "
        f"it: the parser should not emit it).")


def validate_transactions(txs: List[Dict[str, Any]],
                          lint: bool = False) -> Tuple[List[str], List[str]]:
    """Validate parser-output transaction dicts against the schema.

    Returns (errors, warnings). Errors are convention violations that
    will corrupt downstream math (unknown action, malformed dates, a
    negative trade net, a non-positive split ratio, missing required
    fields, and a trade notional far from qty*price*multiplier when the
    parser DECLARED the row's `multiplier`). Warnings are
    suspicious-but-survivable (unknown market suffix, the same notional
    gap on a row whose multiplier is only guessed). `lint=True` adds
    style-level findings (non-canonical symbol_new spelling) that are
    deliberately silent in everyday runs.
    """
    errors: List[str] = []
    warnings: List[str] = []

    for i, tx in enumerate(txs):
        action = (tx.get('action') or '').upper()
        if action not in KNOWN_ACTIONS:
            errors.append(f"{_who(tx, i)}: unknown action {tx.get('action')!r}")
            continue
        spec = SCHEMA[action]
        if tx.get('staking_reward') is not None:
            try:
                validate_staking_reward(tx['staking_reward'], _who(tx, i))
                if action != 'DIVIDEND':
                    raise ValueError(f"{_who(tx, i)}: staking_reward belongs on the DIVIDEND income leg only")
            except ValueError as exc:
                errors.append(str(exc))

        # Required fields: present and non-empty (strings) / provided
        # (numerics — 0 is a legal value only where it isn't the ratio
        # or the traded quantity, which get their own checks below).
        for field in spec['required']:
            v = tx.get(field, None)
            if v is None or (isinstance(v, str) and not v.strip()):
                errors.append(f"{_who(tx, i)}: missing required field "
                              f"{field!r} — correct the row in the export "
                              f"(or download it again), or enter it as a "
                              f".tt line and delete the row.")

        for field in ('date', 'date_settle'):
            v = tx.get(field)
            if v and not _DATE_RE.match(str(v)):
                errors.append(f"{_who(tx, i)}: {field}={v!r} is not "
                              f"YYYY-MM-DD")
            elif v and _not_a_real_date(v):
                errors.append(f"{_who(tx, i)}: {field}={v!r} is not a "
                              f"calendar date — correct the row in the "
                              f"export (or download it again), or enter "
                              f"it as a .tt line and delete the row.")

        # Every number the checks below compare, before any arithmetic:
        # a NaN or an infinity is refused here, not let through every
        # comparison (TJ-0522).
        _bad = [(f, tx.get(f), why) for f in _NUMERIC_FIELDS
                for why in (_bad_number(tx.get(f)),) if why]
        if _bad:
            for f, v, why in _bad:
                errors.append(f"{_who(tx, i)}: {f}={v!r} is {why} — "
                              f"correct the row in the export (or "
                              f"download it again), or enter it as a "
                              f".tt line and delete the row.")
            continue

        qty = float(tx.get('quantity') or 0.0)
        net = float(tx.get('net_amount') or 0.0)
        price = float(tx.get('price') or 0.0)

        if action in ('BUYSELL', 'ASSIGN'):
            if action == 'BUYSELL' and abs(qty) < _QTY_EPS:
                _dust_trade(tx, i, qty, errors, warnings)
            # A SELL may net negative: closing an option at 0.01 with a
            # 1.00+ commission brings in less than nothing, and the
            # engine books those negative proceeds (engine _ca_trade_money).
            # Refusing them failed every `tjs run` on a routine
            # penny close (audit S017-00). A negative BUY is still wrong.
            _sym = str(tx.get('symbol') or '')
            _fut = _sym.startswith(FUTURES_PREFIXES)
            # A plain-futures BUY at a negative price RECEIVES cash: its
            # signed (negative) cost is the right money, and the
            # magnitude this rule used to force booked the loss as a
            # gain (audit A2-0302).
            _neg_fut_buy = (_fut and not is_option_symbol(_sym)
                            and price < -_MONEY_EPS)
            if (net < -_MONEY_EPS and not qty < -_QTY_EPS
                    and not _neg_fut_buy):
                errors.append(f"{_who(tx, i)}: trade net_amount must be "
                              f">= 0 (got {net}); direction belongs in "
                              f"the quantity sign")
            errors.extend(_negative_price(tx, i, _sym, price))
            # Notional sanity: net_amount vs qty * price * multiplier
            # (brokers round, and fees sit inside net for buys / outside
            # for sells). price==0 rows (crypto awaiting fill-crypto,
            # expiries) are exempt. A row whose parser DECLARES its
            # contract size (`multiplier`: IB carries the statement's
            # own — 1000 for crude oil, 0.1 for a micro, equity
            # option 100) is checked
            # against it and a mismatch is an ERROR: the guess of 1 or
            # 100 drowned every futures row in false positives, so the
            # check could only ever warn. Rows without a declared
            # multiplier keep the guess and stay warn-level.
            # An ASSIGN leg that carries a price (the stock leg at the
            # strike) is checked too, net 0 included: a wrong or blank
            # Proceeds on it booked silently, even a negative ACB (audit
            # S017-02). A zero-price leg (the option side) is exempt.
            _declared_raw = tx.get('multiplier')
            try:
                _has_size = float(_declared_raw or 0.0) > 0
            except (TypeError, ValueError):
                _has_size = False
            # A futures contract size is never guessed: the 1 (or 100)
            # guess put an ATTENTION on every generic-importer futures
            # row (audit A2-1082). Checked only when declared.
            if price > 0 and (net > 0 if action == 'BUYSELL'
                              else abs(qty) > _QTY_EPS) \
                    and not (_fut and not (_has_size
                                           and action == 'BUYSELL')):
                declared = tx.get('multiplier')
                try:
                    declared = float(declared) if declared else 0.0
                except (TypeError, ValueError):
                    declared = 0.0
                if action == 'ASSIGN':
                    declared = 0.0          # warn-level: never declared
                if declared > 0:
                    mult = declared
                else:
                    mult = (100.0 if is_option_symbol(tx.get('symbol') or '')
                            else 1.0)
                expected = abs(qty) * price * mult
                fees = (abs(float(tx.get('commission') or 0.0))
                        + abs(float(tx.get('fee') or 0.0)))
                gap = abs(expected - abs(net))
                if gap > fees + max(5.0, 0.02 * expected):
                    msg = (f"{_who(tx, i)}: net_amount {M.shown(net, 2):,.2f} is far "
                           f"from qty*price"
                           f"{f'*{mult:g}' if mult != 1 else ''} = "
                           f"{M.shown(expected, 2):,.2f} (±fees {M.shown(fees, 2):,.2f})")
                    if declared > 0:
                        errors.append(f"{msg} — possible data typo; "
                                      f"silent wrong money if real")
                    else:
                        warnings.append(
                            f"{ATTENTION_TAG}{msg} — the booked cost or "
                            f"proceeds is net_amount: check the row (a "
                            f"price in another currency, e.g. a DRIP "
                            f"REINV@U$ on a CAD row, is harmless; a "
                            f"wrong Proceeds/Value column is wrong money)")

        elif action == 'SPLIT':
            if qty <= 0:
                errors.append(f"{_who(tx, i)}: SPLIT ratio (quantity) must "
                              f"be > 0, got {qty} — a 0 ratio wipes the "
                              f"pool")
            if lint:
                new = tx.get('symbol_new') or ''
                if new and new == tx.get('symbol'):
                    warnings.append(
                        f"{_who(tx, i)}: symbol_new == symbol is the "
                        f"legacy plain-split spelling; canonical is "
                        f"symbol_new='' (both are normalized downstream)")

        # A bare (crypto) symbol settles on its trade date; a later
        # settle date is an equity/option cycle applied to a 24/7 asset
        # (a Dec-31 sale then lands in the next year — S065-13).
        _bare = tx.get('symbol') or ''
        if (action == 'BUYSELL' and _bare and '.' not in _bare
                and not _bare.startswith(FUTURES_PREFIXES)
                and not is_option_symbol(_bare)
                and tx.get('date_settle') and tx.get('date')
                and tx['date_settle'] != tx['date']):
            warnings.append(f"{_who(tx, i)}: bare (crypto) symbol settles "
                            f"{tx['date_settle']}, not on its trade date "
                            f"— crypto has no settlement cycle")

        # An option EXPIRY (a no-money BUYSELL leg) is dated its expiry
        # day: one that expires Dec 31 and "settles" Jan 2 moves its loss
        # to the next year (CA-DATE-08 / US-DATE-08; the twin of the
        # crypto check, audit A2-1088). A trade or an exercise on the
        # expiry day really settles T+1 (CA-DATE-04) and is not flagged.
        if action == 'BUYSELL' and tx.get('date_settle') \
                and abs(price) < _MONEY_EPS and abs(net) < _MONEY_EPS \
                and is_option_symbol(_bare):
            from taxjson.lib.option_symbols import parse_option_expiry
            _exp = parse_option_expiry(_bare)
            if _exp and str(tx['date_settle']) > _exp:
                warnings.append(f"{_who(tx, i)}: the option expiry "
                                f"settles {tx['date_settle']}, after the "
                                f"expiry day {_exp} — an expiry is dated "
                                f"its expiry day")

        # Suffix sanity: dotted symbols must end in a known market
        # suffix (bare symbols are crypto and exempt). OCC option
        # symbols carry their own suffix and match the core regex.
        symbol = tx.get('symbol') or ''
        if '.' in symbol and not is_option_symbol(symbol):
            ext = symbol.rsplit('.', 1)[1].upper()
            if ext not in KNOWN_SUFFIXES:
                warnings.append(f"{_who(tx, i)}: symbol suffix .{ext} is "
                                f"not a known market suffix "
                                f"({', '.join(sorted(KNOWN_SUFFIXES))})")

    return errors, warnings


def render_schema_prompt() -> str:
    """The transaction-schema block for taxjson-generate-parser's LLM
    prompt — generated from SCHEMA so the scaffold can't drift from the
    validator again."""
    lines = [
        "Each transaction is a JSON object. Emit ONLY these actions: "
        + ", ".join(sorted(a for a in KNOWN_ACTIONS if a != 'DISALLOW'))
        + ".",
        "",
        "Universal fields: date (YYYY-MM-DD), time (HH:MM:SS, default "
        "09:30:00), account, description (keep the raw broker text — "
        "security-override matching keys on it), currency.",
        "",
        "Per-action required fields:",
    ]
    for action in sorted(SCHEMA):
        if action == 'DISALLOW':
            continue
        spec = SCHEMA[action]
        lines.append(f"  {action}: requires {', '.join(spec['required'])}"
                     + (f"; optional {', '.join(spec['optional'])}"
                        if spec['optional'] else ""))
    lines += [
        "",
        "Conventions (violations corrupt tax math downstream):",
        "  - Trades (BUYSELL/ASSIGN): net_amount is POSITIVE; the "
        "direction is the SIGN of quantity (+buy / -sell). net_amount is "
        "fee-inclusive for buys, net of fees for sells (a sell whose fee "
        "exceeds its gross nets negative).",
        "  - multiplier (optional, BUYSELL): the contract size when the "
        "export states it (100 per equity option, 1000 per CL future); "
        "a declared multiplier makes |net - qty*price*multiplier| beyond "
        "fees a schema ERROR.",
        "  - Income rows are SIGN-PRESERVING: brokers post negative "
        "reversal rows that must net out — never abs() an amount.",
        "  - DIVIDEND gross_amount is the pre-withholding amount when "
        "known; TAX rows are positive-means-withheld.",
        "  - FEE: net_amount POSITIVE = charged, NEGATIVE = a refund or "
        "rebate (flip the broker's cash sign; never abs()).",
        "  - SPLIT: quantity holds the RATIO (2.0 = 2-for-1). "
        "symbol_new='' for a plain split; a different symbol means a "
        "rename.",
        "  - ADJUST: signed ACB delta in net_amount (negative = "
        "reduction, e.g. return of capital — use "
        "BaseBrokerage.tx_roc_adjust for rows whose description says "
        "RETURN OF CAPITAL).",
        "  - date_settle: use the broker's settlement column when "
        "present; otherwise compute it — equities are era-aware T+2 "
        "(before 2024-05-28 US / 2024-05-27 CA) then T+1: call "
        "BaseBrokerage.equity_settlement_date (do NOT hardcode T+1 for "
        "equities); options are T+1: settlement_date_t1. Crypto and "
        "other round-the-clock assets settle on the TRADE date "
        "(date_settle = date) — no settle helper applies to them.",
        "  - Equity symbols carry a market suffix from the currency "
        "(.US/.TO/...) via BaseBrokerage.apply_currency_suffix; option "
        "symbols are OCC format (BASE + yymmdd + C/P + 8-digit strike) "
        "via format_occ_symbol.",
        "  - Rows you do not handle must be COUNTED, not silently "
        "dropped: classify answers Outcome.skip('<category>') (the "
        "template counts it; never call count_skip for a row you "
        "answer) and emit_skip_summary reports them.",
    ]
    return "\n".join(lines)
