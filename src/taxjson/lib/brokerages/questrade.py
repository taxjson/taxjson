from taxjson.lib.stage_msg import emit_line
from taxjson.lib.out import END_OF_RUN_MARK
import csv
import io
import math
import re
from collections import Counter
from dataclasses import dataclass, field, fields, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List, Dict, Any, Optional, Set, Tuple, NamedTuple

from taxjson.lib.row_types import STOCK_DIVIDEND
from taxjson.lib.cross_listings import _BRW_JOURNAL_RE
from taxjson.lib.questrade_exchanges import (NO_SYMBOL, ExchangePlan, MgrRow, moves,
                                             plan_exchanges)
from taxjson.lib.symbol_codes import _get_desc_key
from taxjson.parsers.protocol import Outcome, Row, builds
from taxjson.lib.brokerages.base import (BaseBrokerage, BrokerageParseError,
                                         carried_text,
                                         is_taxable_account_type, plan_shelter_of,
                                         check_account_plans,
                                         check_account_plans_across,
                                         names_underlying,
                                         ticker_map_joins,
                                         answered_rename_note,
                                         rename_how, rename_reach,
                                         declared_rename_where,
                                         ticker_map_names,
                                         ticker_map_renames,
                                         DESC_NUMBER_RE,
                                         canonical_ca_listing,
                                         decode_broker_text,
                                         desc_number,
                                         income_facts_from_description,
                                         is_roc_description,
                                         parse_strict_number,
                                         refuse_pasted_overlap,
                                         row_content_hash, row_key,
                                         shown_name, unique_shown_names,
                                         zero_units_refusal)
from taxjson.lib.markets_data import known_suffixes
from taxjson.parsers.toolbox.assets import QTY_ZERO
from taxjson.parsers.toolbox.money import (RefundPlanRow, fold_commission_refund,
                                           money_close, plan_refunds,
                                           refund_advice)
from taxjson.parsers.toolbox.expiry import (non_option_expiry_booking_date,
                                            option_expiry_booking_date)
from taxjson.model import money as M
from taxjson.model.transaction import TaxTransaction
from taxjson.parsers.toolbox.descriptions import (PIL_DESC_RE, REINV_CUR,
                                                  _parse_div_qty_rate,
                                                  REINV_CUR_RE,
                                                  REINV_PRICE_RE,
                                                  reinvest_identity_error,
                                                  reinvest_row_price)


# The fields of a booked row (model/transaction `TaxTransaction`): a trade's
# copies are keyed by the id of the row it books (`_planned_copy`, TJ-6097).
_TX_FIELDS = frozenset(f.name for f in fields(TaxTransaction))

_DATE_FMT = "%Y-%m-%d %I:%M:%S %p"
# Every date shape a Questrade export reaches the parser in: the web
# CSV's 12-hour clock, and the ISO forms an .xlsx export turns into
# after pandas ("2025-12-31 00:00:00"), with or without the time.
_DATE_FMTS = (_DATE_FMT, "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
              "%Y-%m-%d")

# The export's columns — ALL required. A renamed/missing column used to
# read as 0 (Commission renamed: every commission vanished; Gross Amount
# renamed: every trade's cost became its commission) or as a default
# currency ('USD') while the parse "succeeded".
_QT_COLUMNS = ('Transaction Date', 'Settlement Date', 'Action', 'Symbol',
               'Description', 'Quantity', 'Price', 'Gross Amount',
               'Commission', 'Net Amount', 'Currency', 'Account #',
               'Activity Type', 'Account Type')


# The column names a row holds, each as a whole cell, when it is the header of
# a second export pasted in (`_read_qt_rows`): no row of the export holds them.
_QT_HEADER_CELLS = 5
# The columns a row can lack and still be booked, said (`_read_qt_rows`).
_QT_ACCOUNT_COLUMNS = ('Account #', 'Activity Type', 'Account Type')


def missing_columns(cells) -> List[str]:
    """The _QT_COLUMNS a header row (the export's FIRST row, as
    _read_qt_rows reads it) lacks. Broker detection uses this same test
    (lib/brokerages/detect.py)."""
    have = {(c or '').strip() for c in cells}
    return [c for c in _QT_COLUMNS if c not in have]


# Registered-plan markers in the Account Type column (a warning that
# matters only in a TAXABLE account stays quiet for these).

# A stock-split distribution (Action DIS) reports the NEW shares in Quantity
# and the held count as "... ON <held> SHS ...". Used to recover the ratio.
_SPLIT_ON_SHS_RE = re.compile(r'\bON\s+' + DESC_NUMBER_RE + r'\s+SH',
                              re.IGNORECASE)

# A STOCK DIVIDEND row (split-share corps like TDb pay non-cash share
# distributions): DIS / 'Dividends' with 'STK DIV' in the description
# and the DELIVERED share count in Quantity. Distinct from STK SPLIT
# (ratio-based) and from cash DIV rows (zero Quantity).
# A US-listed security bought in a CAD-only account (RESP, some RRSPs):
# Questrade settles in CAD and writes the rate into the description —
# Price and Gross Amount are in USD, Net Amount is the CAD actually paid,
# and the Currency column says CAD (the SETTLEMENT currency).
_FX_SETTLED_RE = re.compile(r'EXCHANGE RATE\s+([0-9]+(?:\.[0-9]+)?)', re.IGNORECASE)

# The fraction with every comma captured, judged by desc_number: '1,5'
# read as 1 and '0,5' as no fraction (re-audit A2-1058).
_CIL_RE = re.compile(r'CASH\s+IN\s+LIEU\s+OF\s+' + DESC_NUMBER_RE, re.I)
_STK_DIV_RE = re.compile(r'\bSTK\.?\s+DIV\b|\bSTOCK\s+DIVIDEND\b',
                         re.IGNORECASE)

# Questrade emits internal codes like "S098765" or "A12345" for some
# dividend rows (typically post-transfer-in, before the security is
# linked to its real ticker). Pattern: one letter followed by digits.
_INTERNAL_CODE_RE = re.compile(r'^[A-Z]\d+$')

# Questrade transfer-in rows carry the cost basis (ACB) only in the
# description — "TRANSFER BOOK VALUE <amount>" — no numeric column holds
# it. Extract it so a parsed transfer establishes the right pool size.
_BOOK_VALUE_RE = re.compile(
    r'BOOK\s+VALUE\s+([\d,]+(?:\.\d+)?)', re.IGNORECASE
)
# FCH fee rows name the security only in the description, after the
# share count: "ADR CUSTODY FEE 100 SHARES ABCD RECORD DATE 1/2/25" (Questrade's
# wording; audit R1-77 — only the '# SHARES TKR' placeholder form
# used to match, and the real fee landed on CASH).
_FEE_SHARES_TICKER_RE = re.compile(
    r'(?:#|\b\d[\d,]*(?:\.\d+)?)\s*SHARES\s+([A-Z][A-Z0-9.\-]*)',
    re.IGNORECASE)
# A quantity-bearing zero-cash DIS row of a spinoff / rights chain — a
# corporate-action leg taxjson-corp-actions books (`qt_ca_leg`, the one
# rule both read). Questrade encodes a spin-off in 2-3 DIS rows: "...
# SPINOFF ON 100 SHS FROM SEC# X000003 ..." (the warrant received), "...
# SPINOFF ... RELEASING AS RIGHTS DIST" (taken back), "... PENDING RTS DIST
# ON 1000 SHS REC ..." (the rights credited, no SPINOFF word): either word.
_QT_CA_LEG_RE = re.compile(r'\b(SPINOFF|RTS\s+DIST|RIGHTS\s+DIST)\b',
                           re.IGNORECASE)
# A chain's identity, the same in every leg (`qt_chain_key`): its parent's
# SEC# code and name, its share count (thousands commas part of the
# number: '[\d.]+' stopped at the comma, missed 'ON 1,500 SHS' and showed a
# 150-for-1 ratio, audit S073-02) and its record and pay dates.
_QT_PARENT_RE = re.compile(
    r'FROM\s+SEC#\s+(\S+)\s+(.+?)\s+REC\s', re.IGNORECASE,
)
_QT_ON_SHS_RE = re.compile(
    r'\bON\s+(\d{1,3}(?:,\d{3})+(?:\.\d+)?|[\d.]+)\s+SHS\b', re.IGNORECASE)
# Each date of a payment its words state (`_qt_words_fit`), upper-cased.
_QT_DATE_SAID_RE = re.compile(r'\b(REC|PAY)\s+(\d{1,2})/(\d{1,2})/(?:\d\d)?(\d\d)\b')
_QT_REC_PAY_RE = re.compile(
    r'\bREC\s+(\S+)\s+PAY\s+(\S+)', re.IGNORECASE)
# A BRW listing journal's book value: "... JOURNAL POSITION FROM CAD BOOK
# VALUE: $2468.13 CNV@ 1.3579" (carried as evidence, like RBC's).
_BRW_BOOK_VALUE_RE = re.compile(
    r'BOOK\s+VALUE:?\s*\$?\s*([\d,]+(?:\.\d+)?)', re.IGNORECASE)
# Every comma captured, judged by desc_number: 'CNV@ 1,3579' read as a
# rate of 1 (re-audit A2-0278).
_BRW_CNV_RE = re.compile(r'\bCNV\s*@\s*' + DESC_NUMBER_RE, re.IGNORECASE)
# A zero-cash row stating a book-cost change ("... RETURN OF CAPITAL
# ADJUSTMENT TO BOOK COST $1.16"), the shape RBC exports.
_QT_BOOK_COST_RE = re.compile(r'\bADJUSTMENT\s+TO\s+BOOK\s+COST\b', re.I)
# A dividend Questrade posts NET of non-resident withholding.
_NONRES_NET_RE = re.compile(r'NON-?RES\w*\.?\s+TAX\s+WITH', re.IGNORECASE)


def qt_units_stated(description: str) -> Optional[float]:
    """The units a row's description states it is of ("ON 1,500 SHS")."""
    m = _QT_ON_SHS_RE.search(description)
    try:
        return float(m.group(1).replace(',', '')) if m else None
    except ValueError:      # 'ON 1.5.2 SHS'
        return None


def _journal_root(symbol: str) -> str:
    """The security behind one listing line: SAMPLF.U.TO and SAMPLF.TO -> SAMPLF
    (a BRW journal moves units between the CAD and USD lines)."""
    from taxjson.lib.markets import strip_listing_suffix
    s = strip_listing_suffix((symbol or '').upper())
    return re.sub(r'\.U$', '', s)


# Questrade writes 'Buy'/'Sell' and upper-case codes (DIV, TF6, DIS, ...).
# An export in another case ('BUY', 'buy') was skipped as an unknown
# action and the sale opened a phantom short (audit R1-71).
_QT_ACTION_CANON = {'BUY': 'Buy', 'SELL': 'Sell'}

# The cash rows the position parser leaves out (recognized non-events)
# and its cash events book (`_qt_cash_kind`): deposits and withdrawals
# (pre-release review M8 — the FX-on-cash ledger v2 computed a Questrade
# account's figure without them). One list for both (TJ-2564).
_QT_CASH_MOVE_CODES = ('CON', 'DEP', 'EFT', 'EWD', 'WDR', 'CTR')
_QT_CASH_MOVE_TYPES = ('Deposits', 'Withdrawals', 'Contributions')
# The action codes a branch of classify books in some shape: a row of one
# that no branch takes (an INT row naming a security, a CIL row stating no
# fraction, a deposit code on a row that names a security) is a shape of a
# known action, not an action the parser has never seen (TJ-5614).
_QT_KNOWN_CODES = frozenset(('Buy', 'Sell', 'DIV', 'DIS', 'TF6', 'FCH', 'INT',
                             'LFJ', 'CIL', 'REI', 'BRW', 'FXT', 'EXP', 'ASN',
                             'EX', 'MGR') + _QT_CASH_MOVE_CODES)
# A commission refunded on a trade, posted under a cash Activity Type (the
# owner's ruling of 2026-12-05, backlog TJ-5689; RBC's twin is its "ADJ -
# ACCOUNT ADJUSTMENT CAF - TRADE REBATES" row): an adjustment's action code
# under Deposits, Withdrawals or Contributions whose Description starts
# with the words of a trade or commission rebate, on a row of no Quantity
# whose cash is its Net Amount alone (`_qt_refund_amount`). It is no income
# and no deposit: it lowers the commission of the trade it refunds. Another
# code with those words, the code with other words or with the words inside
# other ones ("NON-TRADE REBATE": the review of TJ-5689), and either under
# another Activity Type (a row under Fees and rebates stays a FEE row) stay
# what they were.
_QT_REFUND_CODES = ('ADJ',)
_QT_REFUND_RE = re.compile(r'^\s*(?:TRADE|COMMISSION)\s+REBATES?\b', re.I)
# The cells a row's money is in, in the order a message names them: a row no
# branch books with any of them not 0 moved cash, and is never a plain skip
# (TJ-5614; RBC tests its Value, the generic importer its amount and fee).
_QT_MONEY_COLUMNS = ('Net Amount', 'Gross Amount', 'Commission')
# Why a non-event of this parser may carry money or a quantity
# (parsers.protocol `Outcome.money_ok`, the template's money rule: backlog
# TJ-5668).
_QT_FX_OK = ("the account's own cash between currencies: the file's cash "
             "events hold both legs, the position books none (docs/limits.md)")
_QT_CASH_MOVE_OK = ("a deposit, a withdrawal or a contribution of cash (no "
                    "symbol, no quantity): a cash move the file's cash events "
                    "hold, no income")
_QT_CA_LEG_OK = ("a leg of a spin-off or rights chain with units and no cash "
                 "in any money cell: the corporate-action stage of `tjs run` "
                 "reads the chain from the export and books it after the "
                 "election, or names it in its own UNBOOKED line when it "
                 "cannot tell which security the units are "
                 "(lib/corp_actions; the parse's note says so when run "
                 "without it)")
_QT_EXCHANGE_OK = ("a leg of a share exchange with units and no cash in any "
                   "money cell: the corporate-action stage of `tjs run` books "
                   "the exchange (lib/questrade_exchanges, TJ-6644), or the "
                   "leg and the row that takes it back move nothing between "
                   "them")
_QT_JOURNAL_OK = ("a transfer journal of cash alone (no shares moved): a cash "
                  "move the file's cash events hold, no income")
_QT_FEE_COUNT_OK = ("a fee row with every money cell 0: a Quantity on it is "
                    "what the fee was charged on, not shares moved (TJ-5657)")


def _canon_action(raw: Optional[str]) -> str:
    a = (raw or '').strip()
    return _QT_ACTION_CANON.get(a.upper(), a.upper())


def _qt_split_words(desc: str) -> bool:
    """A description that says a stock split (`_is_stock_split`)."""
    du = (desc or '').upper()
    return 'STK SPLIT' in du or 'STOCK SPLIT' in du


def qt_ca_leg(row: Dict[str, Any]) -> bool:
    """Whether a row is a leg of a spin-off or rights chain that
    taxjson-corp-actions books (`parse_questrade_corporate_actions`):
    Action DIS as the parser reads it (`_canon_action`: ` dis ` too), a
    description naming the chain (`_QT_CA_LEG_RE`), and no stock split's or
    stock dividend's words (the parser books those rows itself, its split and
    stock-dividend branches first: a row the stage read as a leg too was booked
    twice). The one rule for the stage that books the legs and the parser that
    leaves them to it, and says so (`_build_dividend`; whatever the row's
    Activity Type when it moves shares, `classify`): a leg under Action DIV
    was announced as booked by the stage, which read Action `DIS` as written
    alone, and its shares were booked by no one (backlog TJ-5901)."""
    desc = row.get('Description') or ''
    return (_canon_action(row.get('Action')) == 'DIS'
            and bool(_QT_CA_LEG_RE.search(desc))
            and not _qt_split_words(desc) and not _STK_DIV_RE.search(desc))


def qt_journal_leg(row: Dict[str, Any], q: float) -> bool:
    """Whether a row of Quantity `q` is a BRW journal leg: Action BRW as the
    parser reads it (`_canon_action`), a description naming JOURNAL, units
    moved. The one rule for the branch that books it (`classify`,
    `_build_journal`), the position plan's route (`_qt_route`) and, through
    that route, the journal plan (`_plan_qt_journals`), which pairs the legs worded
    "JOURNAL POSITION TO|FROM <CUR>" and says each other one: a leg worded
    otherwise was booked with no word, the plan reading that wording alone
    (backlog TJ-5904)."""
    return (_canon_action(row.get('Action')) == 'BRW'
            and 'JOURNAL' in (row.get('Description') or '').upper() and abs(q) > 1e-9)


def qt_cil_row(row: Dict[str, Any]) -> bool:
    """Whether a row is a cash in lieu of a fraction (Action CIL as the
    parser reads it, `_CIL_RE`'s words): the parser's branch (`classify`) and
    the stage's reading of a spin-off's fraction take the same rows."""
    return (_canon_action(row.get('Action')) == 'CIL'
            and bool(_CIL_RE.search(row.get('Description') or '')))


def qt_chain_key(description: str, symbol: str) -> tuple:
    """A leg's chain: its record and pay dates, its share count and its
    parent's SEC# code, which every leg names (a placeholder leg carries no
    Symbol, its reversal and repost the real one: the dates and the count
    are the chain's identity, the symbol only the fallback; two parents'
    spin-offs on the same dates and count were one chain, TJ-0751)."""
    m_rp = _QT_REC_PAY_RE.search(description)
    if not m_rp:
        return ('symbol', symbol)
    m_shs = _QT_ON_SHS_RE.search(description)
    m_par = _QT_PARENT_RE.search(description)
    return ('chain', m_rp.group(1), m_rp.group(2),
            m_shs.group(1).replace(',', '') if m_shs else '',
            m_par.group(1).strip().upper() if m_par else '')


def qt_chain_groups(legs: List[Dict[str, Any]]) -> Dict[tuple, List[Dict[str, Any]]]:
    """The legs (dicts with their `description` and `symbol`) by chain
    (`qt_chain_key`), in their order; a leg that names no parent joins the
    chain of its dates and share count when exactly one parent's chain has
    them. The stage books each chain (`parse_questrade_corporate_actions`)
    and the position plan counts it (`_plan_qt_chains`) from these groups."""
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for leg in legs:
        groups.setdefault(qt_chain_key(leg['description'], leg['symbol']),
                          []).append(leg)
    for key in [k for k in groups if k[0] == 'chain' and not k[4]]:
        sib = [k for k in groups
               if k[0] == 'chain' and k[1:4] == key[1:4] and k[4]]
        if len(sib) == 1:
            groups[sib[0]].extend(groups.pop(key))
    return groups


def qt_listing_currency(row: Dict[str, Any]) -> str:
    """A row's listing currency as the stage reads it: the Currency cell
    (USD when blank), a CAD row that says EXCHANGE RATE a US security
    bought from the CAD side."""
    cur = (row.get('Currency') or 'USD').strip().upper()
    if cur == 'CAD' and _FX_SETTLED_RE.search(row.get('Description') or ''):
        cur = 'USD'
    return cur


def qt_traded_listings(rows) -> Dict[str, set]:
    """{bare symbol: listing currencies} from the Trades and Transfers rows
    of an account's exports that are no chain leg (`qt_ca_leg`: a leg under
    Trades or Transfers is the child's row, named by the parent's company,
    TJ-5901), under a ticker, not a code: where a chain's units are booked
    (`qt_chain_target`)."""
    out: Dict[str, set] = {}
    for row in rows:
        if ((row.get('Activity Type') or '').strip() not in ('Trades', 'Transfers')
                or qt_ca_leg(row)):
            continue
        sym = re.sub(r'\.TO$', '', (row.get('Symbol') or '').strip().lstrip('.'),
                     flags=re.IGNORECASE)
        if not sym or _INTERNAL_CODE_RE.match(sym):
            continue
        out.setdefault(sym.upper(), set()).add(qt_listing_currency(row))
    return out


def qt_chain_target(symbol: str, currency: str, traded: Dict[str, set],
                    parent_listing: str = '') -> Tuple[str, str, bool]:
    """(bare symbol, listing currency, whether the parent decided it) of a
    chain booked under `symbol`, its first leg's `currency`: the listing
    its own trades have when they have one (`traded`, `qt_traded_listings`);
    else a CAD leg under a US-listed parent is the US listing too; else the
    leg's currency; a `.TO` symbol with no one traded listing the CAD one."""
    bare = re.sub(r'\.TO$', '', symbol.lstrip('.'), flags=re.IGNORECASE)
    cur = (currency or 'USD').upper()
    listings = traded.get(bare.upper()) or set()
    by_parent = False
    if len(listings) == 1:
        listing = next(iter(listings))
    else:
        by_parent = cur == 'CAD'
        listing = 'USD' if by_parent and parent_listing == 'USD' else cur
    if symbol.upper().endswith('.TO') and len(listings) != 1:
        listing, by_parent = 'CAD', False
    return bare, listing, by_parent


def qt_parents(rows) -> Tuple[Dict[str, set], Dict[tuple, list]]:
    """The tables a chain's parent is looked up in (`qt_chain_parent`), from
    the Trades and Transfers rows of an account's exports (every one: the
    parent is usually bought in an earlier export than the DIS row's, the
    2026-09 audit) that are no chain leg (`qt_ca_leg`: such a leg names the
    child by the parent's company, TJ-5901), under a ticker, not a code:
    company-name key -> {(ticker, listing currency)}, and (ticker, listing
    currency) -> [(ISO day, quantity)]. A Quantity is the parser's strict
    number: a decimal comma is refused, never read 100x too large (the
    S072-17 sibling)."""
    names: Dict[str, set] = {}
    moves: Dict[tuple, list] = {}
    for row in rows:
        if ((row.get('Activity Type') or '').strip() not in ('Trades', 'Transfers')
                or qt_ca_leg(row)):
            continue
        sym = re.sub(r'\.TO$', '', (row.get('Symbol') or '').strip().lstrip('.'),
                     flags=re.IGNORECASE)
        if not sym or _INTERNAL_CODE_RE.match(sym):
            continue
        lst = qt_listing_currency(row)
        key = _get_desc_key(row.get('Description') or '')
        if key:
            names.setdefault(key, set()).add((sym, lst))
        q = parse_strict_number(row.get('Quantity'), field='Quantity',
                                where=f"Questrade {row.get('Symbol') or ''} "
                                      f"row of {row.get('Transaction Date')}",
                                allow_blank=True, blank=0.0)
        moves.setdefault((sym, lst), []).append(
            ((row.get('Transaction Date') or '').strip()[:10], q))
    return names, moves


def qt_chain_parent(rows: List[Dict[str, Any]], parents) -> Tuple[str, str, list]:
    """(SEC# code, company name, listings) of a chain's parent, as the
    corporate-action stage books it and the position plan places the chain
    (`qt_chain_target`'s `parent_listing`: one listing is the parent's): the
    first leg whose words name it (`_QT_PARENT_RE`), and the [(ticker,
    listing currency)] its name trades under in `parents` (`qt_parents`).
    Several (an interlisted company) are narrowed to the one held on the
    chain's first day when one is, never taken by file order (audits
    S073-05, S074-08)."""
    names, moves = parents
    code = name = ''
    for r in rows:
        m = _QT_PARENT_RE.search(r['description'])
        if m:
            code, name = m.group(1).strip(), m.group(2).strip()
            break
    day = min(r['date'] for r in rows)[:10]    # the stage's raw cell, the plan's ISO day
    cands = sorted(names.get(_get_desc_key(name)) or ()) if name else []
    held = [c for c in cands if sum(q for d, q in moves.get(c, ()) if d <= day) > 1e-9]
    return code, name, (held if len(cands) > 1 and len(held) == 1 else cands)


def _qt_cash_kind(action: str, atype: str) -> bool:
    """Whether a row of this action code (`_canon_action`) and Activity
    Type is one the file's cash events are read from: an FX conversion's
    leg (FXT), a deposit, withdrawal or contribution, a transfer journal
    (TF6), stock-lending income (LFJ). classify notes each (`note_cash`)
    whatever the parse makes of it; the finish reads its Quantity and Net
    Amount, which the parse itself never reads on most of them."""
    return (action == 'FXT' or atype == 'FX conversion'
            or action in _QT_CASH_MOVE_CODES or atype in _QT_CASH_MOVE_TYPES
            or action in ('TF6', 'LFJ') or atype == 'Transfers')


def _qt_refund_amount(row: Dict[str, Any]) -> Optional[float]:
    """The cash of a commission refund row (its Net Amount, signed), or
    None for a row the rule does not take (`_QT_REFUND_CODES`,
    `_QT_REFUND_RE`, a cash Activity Type; no Quantity, no Gross Amount, no
    Commission, each cell read): the one test classify, the account's plan
    (`_plan_qt_refunds`) and the cash events share. A row with a cell that
    is no number is not one: the reading that names the cell stays the one
    it had."""
    if not ((row.get('Activity Type') or '').strip() in _QT_CASH_MOVE_TYPES
            and _canon_action(row.get('Action')) in _QT_REFUND_CODES
            and _QT_REFUND_RE.match(row.get('Description') or '')):
        return None
    try:
        qty, gross, comm, net = (
            parse_strict_number(row.get(c), field=c, allow_blank=True, blank=0.0)
            for c in ('Quantity', 'Gross Amount', 'Commission', 'Net Amount'))
    except (ValueError, BrokerageParseError):
        return None
    if abs(qty) > 1e-9 or abs(gross) >= 0.005 or abs(comm) >= 0.005:
        return None
    return net


def _is_qt_header(row: Dict[str, Any]) -> bool:
    """The header repeated as a row: two exports concatenated (each row
    read through its own part's header, `_read_qt_rows`, so whatever the
    order of the columns)."""
    return [(row.get(c) or '').strip() for c in _QT_COLUMNS[:5]] == \
        list(_QT_COLUMNS[:5])


def _qt_part_header(where: str, cells, columns: List[str]) -> Optional[List[str]]:
    """The columns of a second export pasted under the first (`columns`, the
    first header's), where `cells` is its header; None where it is a row. A
    name in other letters is the first header's. Refused where it lacks a
    column or names one twice; one that is the first header cut short before
    the account's columns is that header, and is itself a short row (booked,
    and said: its rows can have the cells)."""
    spelled = {c.casefold(): c for c in (*columns, *_QT_COLUMNS)}
    names = [c if c in columns else spelled.get(c.casefold(), c)
             for c in (v.strip() for v in cells)]
    if len(missing_columns(names)) > len(_QT_COLUMNS) - _QT_HEADER_CELLS:
        return None
    lacks = [c for c in columns if c and c not in names]
    twice = [c for c in _QT_COLUMNS if names.count(c) > 1 and columns.count(c) == 1]
    cut = names == columns[:len(names)] and all(c in _QT_ACCOUNT_COLUMNS for c in lacks)
    if cut or not (lacks or twice):
        return names
    raise BrokerageParseError(
        f"{where}: the header repeats here (two downloads pasted into one "
        f"file) {'without' if lacks else 'with'} the column(s) "
        f"{', '.join(repr(c) for c in lacks or twice)} "
        f"{'of the first one' if lacks else 'twice'}: the rows under it "
        f"cannot be read. Export those dates again with the same columns, as "
        f"a file of their own.")


def _read_qt_rows(path: Path, warn: bool = False) -> List[tuple]:
    """(line number, row) for every data row of a Questrade export. The
    header must carry every column in _QT_COLUMNS. Two exports pasted
    into one file (the header repeated) are read as they are, each through
    its own header (`_qt_part_header`) and given back in the first's columns:
    one whose columns are in another order was read through the first's, 10
    shares at 20.00 as 20 at 10.00 (backlog TJ-6470). Two that share rows are
    refused (refuse_pasted_overlap). The corporate-action stage reads its rows
    here too (lib/corp_actions `parse_questrade_corporate_actions`)."""
    path = Path(path)
    text = decode_broker_text(path.read_bytes(), shown_name(path))
    reader = csv.reader(io.StringIO(text, newline=''))
    header = columns = [h.strip() for h in next(reader, [])]
    missing = missing_columns(header)
    if missing:
        raise BrokerageParseError(
            f"{shown_name(path)}: Questrade export is missing required "
            f"column(s) {', '.join(repr(c) for c in missing)} — "
            f"refusing to guess (a missing money column read as 0 "
            f"corrupts the return). Export Activity with the "
            f"standard English columns.")
    rows = []
    cut_meta: List[int] = []
    for lineno, cells in enumerate((c for c in reader if c), 2):
        names = _qt_part_header(f"{shown_name(path)} line {lineno}", cells, columns)
        if names:
            header, cells = columns if missing_columns(names) else names, names
        # As csv.DictReader makes a row: the cells past the header under None,
        # the ones a short row lacks None.
        row: Dict[Any, Any] = {**dict(zip(header, cells)),
                               **dict.fromkeys(header[len(cells):])}
        if len(cells) > len(header):
            row[None] = cells[len(header):]
        extra = [v for v in (row.get(None) or []) if (v or '').strip()]
        vals = [str(v or '').strip() for k, v in row.items()
                if k is not None]
        if not any(vals) and not extra:
            continue              # blank trailer line: not a row
        # A quote left open inside a field swallows the NEXT row(s) into
        # it and shifts the rest of the line into this row's money
        # columns (audit S062-07; RBC's twin is R1-84). Questrade and
        # pandas both escape quotes, so a hand-edited file is refused.
        spill = next((v for k, v in row.items() if k is not None
                      and ('\n' in (v or '') or '\r' in (v or ''))), None)
        if spill is not None or extra:
            raise BrokerageParseError(
                f"{shown_name(path)} line {lineno}: "
                + (f"a cell spans a line break ({spill[:60]!r})"
                   if spill is not None else
                   f"the row has {len(header) + len(row.get(None) or [])} "
                   f"cells for {len(header)} columns (extra: {extra[:3]})")
                + " — an unescaped quote or comma swallowed or shifted "
                  "cells; refusing to guess which row they belong to. "
                  "Fix the stray quote/comma in the CSV and re-run.")
        short = [k for k, v in row.items() if k is not None and v is None]
        if short and all(k in _QT_ACCOUNT_COLUMNS for k in short):
            # Only the trailing account columns are cut: the money and
            # the Action code are all there. Booked, but said (once per
            # file) — the account check and the Activity Type fallbacks
            # cannot see the row.
            if warn and not cut_meta:
                emit_line(f"warning: ATTENTION: {shown_name(path)} line {lineno}: the "
                      f"row has no {', '.join(short)} cell(s) (fewer cells "
                      f"than the header) — booked from its Action code; "
                      f"re-export the file if this is not a hand-made "
                      f"fixture.")
            cut_meta.append(lineno)
            short = []
        if short:
            # Fewer cells than the header (a cut-off row): the missing
            # trailing cells read as blank and the row was booked
            # (re-audit A2-1042, the Questrade half; Webull, RBC, Kraken
            # and IB refuse the same).
            raise BrokerageParseError(
                f"{shown_name(path)} line {lineno}: the row has "
                f"{len(header) - len(short)} cells for {len(header)} "
                f"columns (missing: {', '.join(short[:4])}) — a truncated "
                f"row; refusing to read the missing cells as blank. "
                f"Re-export the file.")
        if header != columns:
            row = {c: row.get(c, None if c else '') for c in columns}
        rows.append((lineno, row))
    segs: List[tuple] = [(2, [])]
    for lineno, row in rows:
        if _is_qt_header(row):
            segs.append((lineno, []))
        else:
            segs[-1][1].append((lineno, tuple(
                str(v or '').strip() for k, v in row.items()
                if k is not None)))
    refuse_pasted_overlap(shown_name(path), segs, "the header")
    return rows


_QT_NUMBER_COLUMNS = ('Quantity', 'Price', 'Gross Amount', 'Commission',
                      'Net Amount')


def blank_symbol_twins(rows) -> List[Tuple[int, int]]:
    """(line of the row that names its symbol, line of the blank one) for
    each pair of `rows` ((line number, row) of one export) that are equal
    in every cell but Symbol, one blank and one not. Questrade's API
    returns a re-fetched activity with its symbol blank, and `tjs fetch`
    before backlog TJ-4955 kept it as a second row: the parser reads the
    blank row's contract from its description and books the trade twice.
    Numbers are compared by value (10 and 10.0), the rest as written.

    A blank-Symbol row with no such partner (a fee, an FX conversion, a
    transfer) is no pair. In a group each blank row is paired with one
    named row, in file order; a blank row beyond the named ones is not
    paired (it is then no copy of them). The header repeated is no row."""
    def cell(col, v):
        v = str(v or '').strip()
        if col in _QT_NUMBER_COLUMNS:
            try:
                d = Decimal(v)
            except (InvalidOperation, ValueError):
                return v
            return d if d.is_finite() else v
        return v
    groups: Dict[tuple, Tuple[List[int], List[int]]] = {}
    for lineno, row in rows:
        if _is_qt_header(row):
            continue
        key = tuple((k, cell(k, v)) for k, v in row.items()
                    if k is not None and k != 'Symbol')
        named, blank = groups.setdefault(key, ([], []))
        (named if (row.get('Symbol') or '').strip() else blank).append(lineno)
    return sorted(pair for named, blank in groups.values()
                  for pair in zip(named, blank))


_QT_TWINS_SHOWN = 3     # pairs a file's ATTENTION names; the rest counted


def _warn_blank_symbol_twins(shown: str, rows) -> None:
    """The file's ATTENTION for its `blank_symbol_twins`: the first
    _QT_TWINS_SHOWN pairs named and the rest counted (a re-run names
    them once these are repaired), nothing dropped (the file alone
    cannot tell a copy from a second fill whose symbol came back
    blank). In `tjs run`'s end-of-run list too (END_OF_RUN_MARK). It
    says what is so of every pair: a pair's rows may both be booked
    (an option, read from its description: the trade counts twice),
    neither (a row with no cash and no units), or the blank one refused
    further on (a share trade with no symbol)."""
    pairs = blank_symbol_twins(rows)
    if not pairs:
        return
    by_line = dict(rows)

    def what(named: int, blank: int) -> str:
        r = by_line[named]
        row = ' '.join(x for x in (
            (r.get('Transaction Date') or '').strip()[:10],
            (r.get('Action') or '').strip(),
            (r.get('Symbol') or '').strip()) if x)
        return f"({row}; the blank one is line {blank})"
    n = len(pairs)
    more = n - _QT_TWINS_SHOWN
    emit_line(
        f"warning: ATTENTION: {END_OF_RUN_MARK}{shown}: "
        + (f"lines {pairs[0][0]} and {pairs[0][1]} differ only by a blank "
           f"Symbol: probably one trade fetched twice {what(*pairs[0])}"
           if n == 1 else
           f"{n} pairs of rows differ only by a blank Symbol, each "
           f"probably one trade fetched twice: "
           + '; '.join(f"lines {a} and {b} {what(a, b)}"
                       for a, b in pairs[:_QT_TWINS_SHOWN])
           + (f"; and {more} more (named once these are repaired)"
              if more > 0 else ""))
        + ". Where both rows of a pair are booked, the position, the "
          "cash and the gain or loss count the trade twice. Run `tjs "
          "fetch` over those dates again: it drops the blank row when "
          "Questrade's download holds the trade once. If the pair "
          "stays, check the broker's statement: delete the blank row "
          "when it shows one trade, keep both when it shows two. Then "
          "`tjs run`.")


@dataclass
class QtAccountContext:
    """Identity maps learned from ALL of one account's Questrade exports
    (audit R1-67: a dividend or ROC under an internal code whose trade
    sits in LAST year's export stayed on a phantom code pool and the ROC
    became a s.40(3) gain). A lone file gets a context of its own."""
    files: List[str]
    # desc key -> {(symbol as exported, listing currency), ...}
    desc_to_ticker: Dict[str, set]
    # symbol as exported (upper) -> the listing currencies it trades in
    sym_curs: Dict[str, set]
    # listing symbol -> [(date, signed quantity)] from Trades/Transfers
    timelines: Dict[str, List[Tuple[str, float]]]
    messages: List[str] = field(default_factory=list)
    emitted: bool = False
    # Reversal pairing across ALL of the account's exports (see
    # _plan_qt_reversals): file -> line numbers of originals a reversal
    # cancels (every overlapping copy), and of the reversals paired.
    rev_drop: Dict[str, set] = field(default_factory=dict)
    rev_paired: Dict[str, set] = field(default_factory=dict)
    # Keys learned from Transfers rows that no Trades key prefixes: they
    # may carry the delivering dealer's name after the security's.
    transfer_keys: set = field(default_factory=set)
    # Internal codes `tjs run` resolved from the project's other
    # exports (lib/symbol_codes, `--symbol-codes`): code -> {symbol,
    # currency, how, evidence}; and the codes it could not, with why.
    inferred: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    unresolved: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Codes already warned about: ONE line per code per account, not
    # per file or row.
    code_warned: set = field(default_factory=set)
    # BRW currency journals (_plan_qt_journals): (file, line) -> the
    # leg's listing and its pair id ('' for a lone leg); internal codes
    # resolved from a journal leg of the same name in the same account:
    # code -> {symbol, currency, how, evidence} (symbol_codes' record).
    journal_legs: Dict[Tuple[str, int], Dict[str, Any]] = field(
        default_factory=dict)
    journal_codes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # The description keys each journal leg's listing moves under (the
    # legs are no Trades or Transfers row: `lines_named`, TJ-5947).
    journal_names: Dict[str, set] = field(default_factory=dict)
    # Every broker account (`Account #`) in ANY of the account's exports:
    # its Account Types, and the files (resolved paths) that hold it. The
    # taxable-versus-registered check spans the files (backlog TJ-0527):
    # the same rows split into two exports were booked unchecked.
    plan_types: Dict[str, set] = field(default_factory=dict)
    plan_files: Dict[str, set] = field(default_factory=dict)
    plans_checked: bool = False
    # Planned at the first parse (plan_rows), when the codes `tjs
    # run` resolved are known: the reversal pairing above, and each
    # broker account's signed position per listing (_plan_qt_positions)
    # that tells a split on a short position from a reverse split.
    rows_planned: bool = False
    positions: Dict[Tuple[str, str], List[Tuple[str, float]]] = field(
        default_factory=dict)
    # The spin-off or rights chains whose booking the plan cannot place
    # (`_plan_qt_chains`): a split whose side they could change is refused
    # (`chain_doubt`), never read on a guess (TJ-5900).
    unsure_chains: List["QtUnsureChain"] = field(default_factory=list)
    # The account's share exchanges (`MGR` rows), planned with the positions,
    # and the listings those rows name (TJ-6644).
    exchanges: ExchangePlan = field(default_factory=ExchangePlan)
    mgr_listings: set = field(default_factory=set)
    # Commission refunds (`_qt_refund_amount`, backlog TJ-5689), planned
    # with them (`_plan_qt_refunds`), by (file, line) of every copy of a
    # row: the refunds booked against a trade (-> that trade's file as
    # messages name it, its line and what it is), the ones no trade took
    # (-> why), and each trade's refunds [(day, cash)].
    refund_trade: Dict[Tuple[str, int], Tuple[str, int, str]] = field(
        default_factory=dict)
    refund_unmatched: Dict[Tuple[str, int], str] = field(default_factory=dict)
    trade_refunds: Dict[Tuple[str, int], List[Tuple[str, float]]] = field(
        default_factory=dict)

    def chain_doubt(self, listing: str, date: str, account: str,
                    pos: float) -> Optional["QtUnsureChain"]:
        """The first chain the plan could not place (`unsure_chains`),
        dated before `date`, that could be booked on `listing` in broker
        account `account` and whose units, its own or with the earlier
        such chains' (each one's most), could turn the position `pos` from
        long to short or back, else None: two chains each too small to turn
        it were read one at a time, and the split booked on the guess."""
        short, most = pos < -1e-9, 0.0
        for ch in self.unsure_chains:
            if (ch.date >= date or listing not in ch.listings
                    or (account and ch.accounts and account not in ch.accounts)):
                continue
            most += max(ch.units, default=0.0)
            if any((pos + c < -1e-9) != short for c in (*ch.units, most)):
                return ch
        return None

    def add_codes_note(self) -> None:
        """ONE note per account for every internal code booked under a
        ticker: those `tjs run` inferred from the other exports and
        those a journal leg of the account names (lib/symbol_codes)."""
        codes = {**self.journal_codes, **self.inferred}
        if codes:
            from taxjson.lib.symbol_codes import codes_note
            self.messages.append(codes_note(codes))

    def key_candidates(self, key: str, transfer_row: bool = False) -> set:
        """{(symbol, currency)} for a description key: the exact key;
        else, for a TRANSFER row (whose description may name the
        delivering dealer after the security), the longest known key
        that is a word prefix of it; else, for any other row, the
        transfer keys it is a word prefix of; else, a class share's
        key (KEY CL X) when exactly one class is known. Derived from the
        rows — no list of dealer names (owner, 2026-10-04)."""
        if not key:
            return set()
        hit = self.desc_to_ticker.get(key)
        if hit:
            return hit
        if transfer_row:
            best = max((k for k in self.desc_to_ticker
                        if key.startswith(k + " ")), key=len, default=None)
            return set(self.desc_to_ticker[best]) if best else set()
        out: set = set()
        for t in self.transfer_keys:
            if t.startswith(key + " "):
                out |= self.desc_to_ticker.get(t, set())
        if out:
            return out
        cls = [k for k in self.desc_to_ticker
               if re.fullmatch(re.escape(key) + r" CL [A-Z]", k)]
        return set(self.desc_to_ticker[cls[0]]) if len(cls) == 1 else set()

    def lines_named(self, helper, root: str, key: str) -> Dict[str, str]:
        """{listing: verdict} for each line of `root` the account's exports
        use (trades, transfers in, both legs of a journal): how its names
        there compare with `key`, a split row's company name
        (lib/listing_evidence `name_verdict`; equal where `key_candidates`
        finds it under the key). What the merge places the row by (tax-logic
        CA-XLIST-02, backlog TJ-5947)."""
        from taxjson.lib.cross_listings import listing_root
        from taxjson.lib.listing_evidence import EQUAL, merge_verdicts, name_verdict
        from taxjson.lib.listing_evidence import DIFFERENT
        names: Dict[str, set] = {}
        for k, pairs in self.desc_to_ticker.items():
            for s, c in pairs:
                names.setdefault(helper.apply_currency_suffix(s, c), set()).add(k)
        traded = {lst: set(keys) for lst, keys in names.items()}
        for lst, keys in self.journal_names.items():
            # A journal leg's listing is its currency's: its name is no
            # name for a line whose trades name only other companies
            # (TJ-5947).
            own = traded.get(lst, set())
            names.setdefault(lst, set()).update(
                k for k in keys
                if not own or any(name_verdict(k, o) != DIFFERENT for o in own))
        equal = {helper.apply_currency_suffix(s, c) for s, c in self.key_candidates(key)}
        return {lst: EQUAL if lst in equal else merge_verdicts(
                    name_verdict(key, k) for k in sorted(keys))
                for lst, keys in sorted(names.items())
                if listing_root(lst) == root}

    def line_names(self, helper, root: str) -> Dict[str, str]:
        """{listing: the first name (description key) the account's exports
        use it under} for each line of `root` the trades, transfers and
        journals name: the words the merge's second reading names a line
        by (TJ-5947)."""
        from taxjson.lib.cross_listings import listing_root
        names: Dict[str, set] = {}
        for k, pairs in self.desc_to_ticker.items():
            for s, c in pairs:
                names.setdefault(helper.apply_currency_suffix(s, c), set()).add(k)
        for lst, keys in self.journal_names.items():
            names.setdefault(lst, set()).update(keys)
        return {lst: sorted(keys)[0] for lst, keys in sorted(names.items())
                if keys and listing_root(lst) == root}

    def emit(self) -> None:
        if self.emitted:
            return
        self.emitted = True
        for m in self.messages:
            emit_line(m)

    def plan_rows(self, helper) -> None:
        """The plans that resolve a row's symbol as parse_file does
        (so after `prepare_files` has the inferred codes): once."""
        if self.rows_planned:
            return
        self.rows_planned = True
        _plan_qt_reversals(self, helper)
        _plan_qt_positions(self, helper)
        _plan_qt_refunds(self, helper)

    def position_on(self, listing: str, date: str, *,
                    before: bool = False, account: str = '') -> float:
        """Broker account `account`'s signed position in `listing` on
        `date` (`before`: not counting that day's rows)."""
        return sum(q for d, q in self.positions.get((account, listing), ())
                   if (d < date if before else d <= date))


def build_qt_account_context(paths, *, helper=None) -> QtAccountContext:
    helper = helper or QuestradeBrokerage()
    files = list(dict.fromkeys(str(Path(p).resolve()) for p in paths))
    ctx = QtAccountContext(files=files, desc_to_ticker={}, sym_curs={},
                           timelines={})
    by_name: Dict[tuple, set] = {}
    where: Dict[str, str] = {}
    trade_keys: set = set()
    # {(listing, date, quantity, a trade's booked row's id: `_planned_copy`,
    # else the row's content): {file: copies}}.
    copies: Dict[tuple, Dict[str, int]] = {}
    for k in files:
        for lineno, row in _read_qt_rows(Path(k)):
            acct = (row.get('Account #') or '').strip()
            if acct and not _is_qt_header(row):
                ctx.plan_types.setdefault(acct, set()).add(
                    (row.get('Account Type') or '').strip())
                ctx.plan_files.setdefault(acct, set()).add(k)
            act = (row.get('Activity Type') or '').strip()
            if _canon_action(row.get('Action')) == 'MGR':
                ctx.mgr_listings.add(helper.apply_currency_suffix(
                    (row.get('Symbol') or '').strip().upper(), qt_listing_currency(row)))
            if act not in ('Trades', 'Transfers') or qt_ca_leg(row):
                # (a chain's leg is no trade of its listing: under Trades or
                # Transfers it named the child by the parent's company and
                # bound the parent's dotted dividends to it, TJ-5901)
                continue
            sym = (row.get('Symbol') or '').strip().lstrip('.').upper()
            cur = (row.get('Currency') or '').strip().upper()
            desc = row.get('Description') or ''
            if cur == 'CAD' and _FX_SETTLED_RE.search(desc):
                cur = 'USD'          # listing currency, not settlement
            if not sym or not cur or _INTERNAL_CODE_RE.match(sym):
                continue
            key = _get_desc_key(desc)
            if key:
                ctx.desc_to_ticker.setdefault(key, set()).add((sym, cur))
                (trade_keys.add(key) if act == 'Trades'
                 else ctx.transfer_keys.add(key))
            if helper.parse_option_from_description(desc):
                continue             # a contract, not a listing
            ctx.sym_curs.setdefault(sym, set()).add(cur)
            dt = helper.parse_date(
                (row.get('Transaction Date') or '').strip(), *_DATE_FMTS)
            try:
                q = parse_strict_number(row.get('Quantity'),
                                        field='Quantity', allow_blank=True,
                                        blank=0.0)
            except BrokerageParseError:
                continue             # parse_file names the row
            action = _canon_action(row.get('Action'))
            if act == 'Trades':
                if action not in ('Buy', 'Sell'):
                    continue
                q = -abs(q) if action == 'Sell' else abs(q)
            if dt is None or abs(q) < 1e-12:
                continue
            listing = helper.apply_currency_suffix(sym, cur)
            try:
                net = _qt_cell_value(row, 'Net Amount')
            except BrokerageParseError:
                net = (row.get('Net Amount') or '').strip()  # parse_file names it
            # A trade by the id of the row it books, as the book keeps its
            # copies (`_planned_copy`, TJ-6097); a transfer by its cells.
            booked = helper._planned_copy(row, lineno)
            per = copies.setdefault(
                (listing, dt.strftime('%Y-%m-%d'), q, acct, *booked) if booked else
                (listing, dt.strftime('%Y-%m-%d'), q, acct, action,
                 (row.get('Symbol') or '').strip().upper(),
                 ' '.join(desc.split()).upper(), net, cur), {})
            per[k] = per.get(k, 0) + 1
            where.setdefault(listing, Path(k).name)
            if key:
                by_name.setdefault((key, cur), set()).add(listing)
    # A transfer key that a trade key prefixes ("<SECURITY> <DEALER>")
    # is that security's key.
    for tk in sorted(ctx.transfer_keys - trade_keys):
        base = max((k for k in trade_keys if tk.startswith(k + " ")),
                   key=len, default=None)
        if base is None:
            continue
        ctx.desc_to_ticker.setdefault(base, set()).update(
            ctx.desc_to_ticker.pop(tk, set()))
        for (bk, bc) in [x for x in by_name if x[0] == tk]:
            by_name.setdefault((base, bc), set()).update(
                by_name.pop((bk, bc)))
    ctx.transfer_keys -= trade_keys
    ctx.transfer_keys &= set(ctx.desc_to_ticker)
    # A row in two overlapping downloads is ONE broker row: its copies
    # are counted per file (as _plan_qt_positions does). A sale counted
    # twice made a flat listing read short, and a false "looks renamed"
    # ATTENTION followed (backlog TJ-1122).
    for ck, per in copies.items():
        ctx.timelines.setdefault(ck[0], []).extend(
            [(ck[1], ck[2])] * max(per.values()))
    for tl in ctx.timelines.values():
        tl.sort(key=lambda e: (e[0], -e[1]))
    _detect_qt_ticker_changes(ctx, by_name, where)
    _plan_qt_journals(ctx, helper)
    return ctx


def _quiet_resolver(ctx: QtAccountContext, helper) -> 'QuestradeBrokerage':
    """A parser bound to `ctx` that resolves a row's symbol as
    parse_file does (`_resolve_symbol(..., quiet=True)`): the plans key
    a row by the security it is booked on, not by its Symbol cell (bare
    SYN and SYN.TO on a CAD row, or an internal code its name resolves,
    are one listing: backlog TJ-0761)."""
    h = type(helper)()
    h.account_context = ctx
    h._ctx = ctx
    h._ambiguous_warned = set()
    h.lint_findings = []
    return h


def _qt_booked_listing(row, h, rei: bool = False) -> Optional[str]:
    """The listing parse_file books a non-trade row on, or None (no
    Currency: parse_file refuses the row)."""
    cur = (row.get('Currency') or '').strip().upper()
    if not cur:
        return None
    sym, scur = h._resolve_symbol(row, cur, rei=rei, quiet=True)
    sym = (sym or '').replace(' ', '.')
    return h.apply_currency_suffix(sym, scur) if sym else None


def _journal_listing(ctx: QtAccountContext, helper, sym: str, cur: str,
                     partner: str, key: str) -> str:
    """The listing one leg of a BRW currency journal moves: the
    security's line in the leg's currency. Questrade's website export
    names both legs by the bare symbol (QZD); its API export by the
    listing (QZD.TO / QZD.U.TO).

    - A Canadian listing in the Symbol column is the leg's line.
    - The CAD line of a bare symbol is its Canadian listing (SYM.TO).
    - The USD line: the listing this account's own USD rows of the same
      security (same description) are booked under, when exactly one;
      else the market's convention for a Canadian listing's US-dollar
      unit class (markets.usd_unit_listing: SYM.U.TO).
    A ticker.map EXTRACT line still rewrites the row after the parse."""
    from taxjson.lib.markets import usd_unit_listing
    if sym and canonical_ca_listing(sym, cur) is not None:
        return helper.apply_currency_suffix(sym, cur)
    base = sym if sym and not _INTERNAL_CODE_RE.match(sym) else partner
    if cur == 'CAD' and base:
        return helper.apply_currency_suffix(_journal_root(base), 'CAD')
    if cur == 'USD' and base:
        own = sorted({helper.apply_currency_suffix(s, c)
                      for s, c in ctx.desc_to_ticker.get(key, ())
                      if c == 'USD'})
        if len(own) == 1:
            return own[0]
        return usd_unit_listing(_journal_root(base))
    return helper.apply_currency_suffix(sym, cur)


def _plan_qt_journals(ctx: QtAccountContext, helper) -> None:
    """Pair the BRW currency-journal legs of one account (tax-logic
    CA-XLIST-03): an out-leg "<NAME> JOURNAL POSITION TO USD" (-q, in
    CAD) and an in-leg "<NAME> JOURNAL POSITION FROM CAD BOOK VALUE: $X
    CNV@ r" (+q, in USD) — or TO CAD / FROM USD the other way — of the
    same Account #, day, description and quantity are one journal
    between the security's CAD and USD lines (Norbert's gambit). Each
    leg gets its line's listing (_journal_listing) and the pair an id
    the parsed rows carry (`journal_pair`: `tjs run` joins the two
    lines as a ticker.map JOURNAL line would). An internal code whose
    rows have a journal leg's description in the same account and
    currency is that leg's listing (journal_codes). A leg with no
    partner is said as ATTENTION, naming both shapes. The plan reads the
    rows the parse books as journal legs, and a leg of that wording under
    Transfers, which the transfer branch books as a TRANSFER (its code
    resolved through it, its lone leg said), and no others (`_qt_route`,
    in classify's order: a leg of either wording under Dividends, an FX
    conversion or a fee is that branch's, and was said "booked as a
    transfer leg" though it was not); one whose words are not that shape
    has no partner the plan can find, and is said too, booked on its own
    Symbol cell as before (TJ-5904)."""
    legs: List[Dict[str, Any]] = []
    for k in ctx.files:
        for lineno, row in _read_qt_rows(Path(k)):
            if _canon_action(row.get('Action')) != 'BRW':
                continue
            desc = row.get('Description') or ''
            try:
                q = parse_strict_number(row.get('Quantity'),
                                        field='Quantity', allow_blank=True,
                                        blank=0.0)
            except BrokerageParseError:
                continue                 # parse_file names the row
            dt = helper.parse_date(
                (row.get('Transaction Date') or '').strip(), *_DATE_FMTS)
            route, m = _qt_route(row, helper, q), _BRW_JOURNAL_RE.search(desc)
            if dt is None or not (route == 'journal' or (
                    route == 'transfer' and m and qt_journal_leg(row, q))):
                continue                 # another branch's row, or none's
            if not m:
                # Booked as a journal leg, with no partner the plan can
                # find: said. A blank Symbol `_build_journal` refuses.
                cell = (row.get('Symbol') or '').strip()
                if cell:
                    ctx.messages.append(_journal_attention(
                        k, lineno, desc, q,
                        helper.apply_currency_suffix(
                            cell.upper(), (row.get('Currency') or '').strip().upper()),
                        None))
                continue
            legs.append({
                'file': k, 'line': lineno, 'q': q, 'desc': desc,
                'acct': (row.get('Account #') or '').strip(),
                'date': dt.strftime('%Y-%m-%d'),
                'way': m.group(1).upper(), 'to': m.group(2).upper(),
                'cur': (row.get('Currency') or '').strip().upper(),
                'cell': (row.get('Symbol') or '').strip(),
                'sym': (row.get('Symbol') or '').strip().lstrip('.')
                .upper(),
                'key': _get_desc_key(desc), 'pair': ''})
    if not legs:
        return
    n = 0
    for o in legs:
        if o['q'] > 0 or o['way'] != 'TO' or o['pair']:
            continue
        for i in legs:
            if (i['q'] < 0 or i['way'] != 'FROM' or i['pair']
                    or (i['acct'], i['date'], i['key'])
                    != (o['acct'], o['date'], o['key'])
                    or abs(i['q'] + o['q']) > 1e-6
                    or i['cur'] != o['to'] or o['cur'] != i['to']
                    or i['cur'] == o['cur']):
                continue
            n += 1
            o['pair'] = i['pair'] = f"{o['date']}#{n}"
            o['partner'], i['partner'] = i, o
            break
    for g in legs:
        p = g.get('partner')
        psym = p['sym'] if p else ''
        g['listing'] = _journal_listing(
            ctx, helper, g['sym'], g['cur'],
            psym if psym and not _INTERNAL_CODE_RE.match(psym) else '',
            g['key'])
        ctx.journal_legs[(g['file'], g['line'])] = {
            'symbol': g['listing'], 'pair': g['pair']}
        if g['key']:
            ctx.journal_names.setdefault(g['listing'], set()).add(g['key'])
    # Codes named by a journal leg's description, account and currency.
    by_name: Dict[Tuple[str, str, str], int] = {}
    for n, g in enumerate(legs):
        if g['pair'] or g['q'] > 0:      # paired legs, and a lone in-leg
            by_name.setdefault((g['acct'], g['key'], g['cur']), n)
    seen: Dict[str, set] = {}
    for k in ctx.files:
        for _ln, row in _read_qt_rows(Path(k)):
            sym = (row.get('Symbol') or '').strip().lstrip('.').upper()
            if not _INTERNAL_CODE_RE.match(sym):
                continue
            desc = row.get('Description') or ''
            if helper.parse_option_from_description(desc):
                continue
            cur = (row.get('Currency') or '').strip().upper()
            if cur == 'CAD' and _FX_SETTLED_RE.search(desc):
                cur = 'USD'              # listing currency
            n = by_name.get(((row.get('Account #') or '').strip(),
                             _get_desc_key(desc), cur))
            seen.setdefault(sym, set()).add(n)
    for code, hits in sorted(seen.items()):
        if len(hits) != 1 or None in hits:
            continue        # rows the journal does not name decide it
        g = legs[next(iter(hits))]
        if any(ticker_map_names(helper.apply_currency_suffix(code, c))
               for c in ('USD', 'CAD', g['cur'])):
            continue        # the user's map decides (as for inference)
        ctx.journal_codes[code] = {
            'symbol': g['listing'], 'currency': g['cur'], 'how': 'journal',
            'evidence': (f"journal {'in' if g['q'] > 0 else 'out'}-leg "
                         f"of {abs(g['q']):g} on {g['date']}, same name "
                         f"in this account")}
    for g in legs:
        moved = g['listing'] or g['cell'].upper()
        if g['pair'] or not moved:
            continue    # (a blank leg nothing names: parse_file refuses it)
        # The journal's source and target currencies, from this leg.
        src, dst = ((g['cur'], g['to']) if g['q'] < 0
                    else (g['to'], g['cur']))
        ctx.messages.append(_journal_attention(
            g['file'], g['line'], g['desc'], g['q'], moved,
            ((g['key'] or g['desc'][:60]).strip(), src, dst)))


def _journal_attention(file, line: int, desc: str, q: float, moved: str,
                       shape: Optional[Tuple[str, str, str]]) -> str:
    """The ATTENTION of a BRW journal leg the plan pairs with no other row
    (`_plan_qt_journals`): `shape`, (name, source, target currency) when its
    words say them, else None (worded otherwise: TJ-5904)."""
    nm, src, dst = shape or ('<NAME>', 'CAD', 'USD')
    why = ("has no partner" if shape else
           "is not worded '<NAME> JOURNAL POSITION TO|FROM <CUR>', so it has no "
           "partner the parser can pair")
    other = "" if shape else ", or the other way"
    join = ("so its units do not move to the other line" if shape else
            "so its units move to the other line only if `tjs run` joins the "
            "two lines by their transfer journal (it says each pair it joins)")
    return (f"warning: ATTENTION: {shown_name(Path(file))} line "
            f"{line}: a BRW journal row ({desc[:90]!r}, "
            f"{q:+g}) {why} — a currency journal is TWO "
            f"rows of one account on one day with the same quantity: "
            f"'{nm} JOURNAL POSITION TO {dst}' (-units, in {src}) and "
            f"'{nm} JOURNAL POSITION FROM {src} BOOK VALUE: $X CNV@ r' "
            f"(+units, in {dst}){other}. Booked as a transfer leg of "
            f"{moved} on its own, {join}: check that the export holds both rows "
            f"(re-export the day), or book the move in a .tt file.")


def journal_codes(paths, *, helper=None) -> Dict[str, Dict[str, Any]]:
    """The internal codes of one account's exports that a BRW journal
    leg of the same name names (_plan_qt_journals): code -> {symbol,
    currency, how: "journal", evidence} — `tjs run` records them
    with the inferred ones (lib/symbol_codes), so `tjs transfers`
    lists them."""
    paths = [Path(p) for p in paths]
    if not any(_canon_action(r.get('Action')) == 'BRW'
               for p in paths for _ln, r in _read_qt_rows(p)):
        return {}
    ctx = build_qt_account_context(paths,
                                   helper=helper or QuestradeBrokerage())
    return dict(ctx.journal_codes)


def scan_code_uses(paths, *, helper=None) -> list:
    """[symbol_codes.CodeUse] for the internal codes in one account's
    exports that the account's own trades and transfers do not resolve
    (the rows _resolve_symbol would keep the code on), and for every code
    that carries a spinoff / rights leg (taxjson-corp-actions books the
    chain under the code-level resolution): the description key, every
    distinct description, the row currencies (listing currency for an
    EXCHANGE RATE row), each transfer-in's (date, quantity), and the
    listings the account's own rows name for some of the code's rows
    (`own`) — what `tjs run` needs to resolve the code."""
    from taxjson.lib.symbol_codes import (CodeUse, desc_cut,
                                          questrade_name,
                                          questrade_own_name)
    helper = helper or QuestradeBrokerage()
    paths = [Path(p) for p in paths]
    if not any(_INTERNAL_CODE_RE.match(
            (r.get('Symbol') or '').strip().lstrip('.').upper())
            for p in paths for _ln, r in _read_qt_rows(p)):
        return []                    # the common case: no code at all
    ctx = build_qt_account_context(paths, helper=helper)
    # listing -> the description keys the account's own rows give it
    keys_of: Dict[str, List[str]] = {}
    for key, hits in sorted(ctx.desc_to_ticker.items()):
        for s_, c_ in sorted(hits):
            keys_of.setdefault(helper.apply_currency_suffix(s_, c_),
                               []).append(key)
    uses: Dict[str, Any] = {}
    descs: Dict[str, List[str]] = {}
    own: Dict[str, Dict[str, List[str]]] = {}
    legs: set = set()
    names: Dict[str, Tuple[str, str]] = {}   # code -> (name, desc)
    for k in ctx.files:
        for _ln, row in _read_qt_rows(Path(k)):
            sym = (row.get('Symbol') or '').strip().lstrip('.').upper()
            if not _INTERNAL_CODE_RE.match(sym):
                continue
            desc = row.get('Description') or ''
            if helper.parse_option_from_description(desc):
                continue
            act = (row.get('Activity Type') or '').strip()
            action = _canon_action(row.get('Action'))
            transfer = act == 'Transfers' or action == 'TF6'
            leg = qt_ca_leg(row)
            d1 = ' '.join(desc.split())
            if d1 and d1 not in descs.setdefault(sym, []):
                descs[sym].append(d1)
            if leg:
                legs.add(sym)
                if sym not in names:
                    names[sym] = (questrade_own_name(desc), '')
            elif sym not in names or not names[sym][1]:
                names[sym] = (questrade_name(desc), desc)
            # A spinoff leg's own name, never its parent's (the key
            # _get_desc_key reads from "... FROM SEC# n <PARENT> REC").
            key = (_get_desc_key(questrade_own_name(desc)) if leg
                   else _get_desc_key(desc))
            cands = (set() if sym in ctx.journal_codes
                     else ctx.key_candidates(key, transfer_row=transfer))
            for s_, c_ in sorted(cands):
                lst = helper.apply_currency_suffix(s_, c_)
                ks = own.setdefault(sym, {}).setdefault(lst, [])
                if not ks:
                    ks.append(key)
                    ks.extend(x for x in keys_of.get(lst, ()) if x != key)
            if sym in ctx.journal_codes or (cands and not leg):
                continue
            cur = (row.get('Currency') or '').strip().upper()
            if cur == 'CAD' and _FX_SETTLED_RE.search(desc):
                cur = 'USD'
            u = uses.get(sym)
            if u is None:
                u = uses[sym] = CodeUse(code=sym, name='')
            u.rows += 1
            key = questrade_name(desc)
            if transfer and key and not u.name:
                u.name = key
                u.name_cut = desc_cut(desc, key)
            if cur and cur not in u.currencies:
                u.currencies.append(cur)
            if not transfer:
                continue
            try:
                q = parse_strict_number(row.get('Quantity'),
                                        field='Quantity', allow_blank=True,
                                        blank=0.0)
            except BrokerageParseError:
                continue                 # parse_file names the row
            dt = helper.parse_date(
                (row.get('Transaction Date') or '').strip(), *_DATE_FMTS)
            if dt is not None and q > 1e-9:
                u.arrivals.append((dt.strftime('%Y-%m-%d'), q))
    for sym, u in uses.items():
        # A name from any row of the code: a row of its own wording
        # first, else a spinoff leg's own name (never the parent's).
        if not u.name and sym in names:
            nm, d = names[sym]
            u.name = nm
            u.name_cut = desc_cut(d, nm) if d else False
        u.descriptions = list(descs.get(sym, ()))
        if sym in legs or u.rows:
            u.own = dict(own.get(sym, {}))
    return [uses[c] for c in sorted(uses)]


def _qt_reversal_kind(row, helper) -> Optional[Tuple[tuple, bool, str]]:
    """(key, is_reversal, date) of a stock-dividend / cash-in-lieu / DRIP
    row the parser pairs with its reversal (the same classification as
    parse_file), else None. Unparseable cells -> None (parse_file names
    the row)."""
    action = _canon_action(row.get('Action'))
    act = (row.get('Activity Type') or '').strip()
    desc = row.get('Description') or ''
    try:
        qty = parse_strict_number(row.get('Quantity'), field='Quantity',
                                  allow_blank=True, blank=0.0)
        net = parse_strict_number(row.get('Net Amount'), field='Net Amount',
                                  allow_blank=True, blank=0.0)
    except BrokerageParseError:
        return None
    dt = helper.parse_date((row.get('Transaction Date') or '').strip(),
                           *_DATE_FMTS)
    if dt is None:
        return None
    date = dt.strftime('%Y-%m-%d')
    if helper._is_stock_split(action, act, desc) \
            and not helper._is_cash_only(row):
        return None
    # The listing each branch of parse_file books the row on (backlog
    # TJ-0761: the Symbol cell as written kept bare SYN and SYN.TO apart).
    if action == 'DIS' and _STK_DIV_RE.search(desc) and abs(qty) > 1e-9:
        sym = _qt_booked_listing(row, helper)
        if sym is None:
            return None
        return ('STK DIV', sym, M.units(abs(qty), 6), 0.0), qty < 0, date
    if qt_cil_row(row):
        try:
            frac = desc_number(_CIL_RE.search(desc).group(1))
        except BrokerageParseError:
            return None                 # parse_file refuses the row
        sym = _qt_booked_listing(row, helper)
        if frac <= 0 or abs(net) <= 0 or sym is None:
            return None
        return ('CIL', sym, M.units(frac, 6), M.units(abs(net), 2)), net < 0, date
    if action == 'REI' or act == 'Dividend reinvestment':
        if abs(qty) <= 1e-12 or abs(net) < 0.005 or (qty > 0) == (net > 0):
            return None
        sym = _qt_booked_listing(row, helper, rei=True)
        if sym is None:
            return None
        return (('REI', sym, M.units(abs(qty), 6), M.units(abs(net), 2)),
                qty < 0, date)
    return None


def _qt_cell_value(row, col: str) -> float:
    """A number cell of a row _qt_reversal_kind classified (so it
    parses) as a value two downloads agree on however they write it:
    10, 10.00 and 10.0000 are one value."""
    v = parse_strict_number(row.get(col), field=col, allow_blank=True,
                            blank=0.0)
    return M.units(v, 9) + 0.0


class _QtEvent(NamedTuple):
    """One broker row of the reversal plan (`_plan_qt_reversals`), an
    original or a reversal: its day, its clock (`_NO_CLOCK` where the exports
    give none, '' where its copies do not state the same), its Description's
    words, and the line of its copy in each file."""
    day: str
    clock: str
    words: str
    lines: Dict[str, int]


def _qt_events(day: str, words: str, per: Dict[str, List[tuple]]) -> List[_QtEvent]:
    """The broker rows of one content key, from its copies per file
    ([(clock, line)]): copy i of a row is the i-th in every file that has
    one. Two downloads that do not hold the same rows of a day pair copies
    with two clocks, and no clock then moves a reversal (`_qt_reversed_row`)."""
    out = []
    for i in range(max(len(at) for at in per.values())):
        row = {f: at[i] for f, at in per.items() if i < len(at)}
        said = {clock for clock, _line in row.values()}
        out.append(_QtEvent(day, said.pop() if len(said) == 1 else '', words,
                            {f: line for f, (_clock, line) in row.items()}))
    return out


def _qt_days_told(contents: List[tuple], first: Dict[str, str]) -> Set[str]:
    """The days on which the clocks can send a reversal of one pairing key to
    an earlier day's row: one export that starts before the day (`first`)
    holds every row of the key any export has on it, each with a clock. On a
    day with a clock on some rows alone, or cut between two exports, the row
    reversed can be one with no clock, or a copy of another: an earlier
    month's row went for it in silence (backlog TJ-6532)."""
    held: Dict[str, Dict[str, Counter]] = {}
    for ck, per in contents:
        for f, at in per.items():
            held.setdefault(ck[0], {}).setdefault(f, Counter()).update(
                (ck, clock) for clock, _ln in at)
    return {day for day, files in held.items()
            if any(first[f] < day and all(c != _NO_CLOCK for _ck, c in mine)
                   and all(other <= mine for other in files.values())
                   for f, mine in files.items())}


def _qt_words_fit(rev: _QtEvent, o: _QtEvent) -> int:
    """How far the words of reversal `rev` name row `o`: 3, the payment dates
    both state are the same (a reversal repeats its original's Description,
    often with a word more); 0, they differ; where they state none, 2 for
    the same words, else 1."""
    a, b = ({k: tuple(map(int, d)) for k, *d in _QT_DATE_SAID_RE.findall(e.words)}
            for e in (rev, o))
    both = a.keys() & b.keys()
    if both:
        return 3 if all(a[k] == b[k] for k in both) else 0
    return 2 if rev.words == o.words else 1


def _qt_came_before(o: _QtEvent, rev: _QtEvent, places) -> int:
    """Whether row `o` of reversal `rev`'s day was posted before it: 2 yes,
    -2 no by their clocks; 1 yes, -1 no by the order the files list them in
    (`places`, `_qt_places`); 0 not told."""
    if not {o.clock, rev.clock} & {'', _NO_CLOCK} and o.clock != rev.clock:
        return 2 if o.clock < rev.clock else -2
    told = {1 if places[f][ln] < places[f][rev.lines[f]] else -1
            for f, ln in o.lines.items()
            if ln in places[f] and rev.lines.get(f) in places[f]
            and places[f][ln][0] == places[f][rev.lines[f]][0]}
    return told.pop() if len(told) == 1 else 0


def _qt_reversed_row(rev: _QtEvent, rows: List[_QtEvent], places,
                     told: bool, alone: bool, settled: bool = True) -> _QtEvent:
    """The row `rev` cancels, of `rows`, the open originals of its key up to
    its day, in order. It is the latest: one of the reversal's own day where
    there is one. A row of an earlier day is taken in its place only where
    the export's own cells say so: every row of the day has a later clock (the
    replacement posted after it was cancelled, and the row reversed stayed
    booked at its own cost and day: backlog TJ-6532), in an export that shows
    the whole day (`told`, `_qt_days_told`), or the payment dates the words
    state are the earlier row's and not the day's, and the file does not
    list the day's first. The order of the file alone moves nothing: a
    download can keep a day's rows as posted under days listed newest first,
    and the same lines then tell the other story. Nor does anything where a
    row of the day has a clock in one export and none, or another, in the
    next: the merge would keep both copies of it. Nor where a second broker
    account holds the same payment (not `alone`): the day would keep one row
    more, and equal rows are numbered over both accounts
    (`disambiguate_split_fills`), so a download cut inside the day gave a row
    another number, and it was booked twice.
    `settled` False: the other story, for the doubt to say
    (`_plan_qt_reversals`): the earlier row wherever its words fit better, or
    as well and nothing puts the day's row before the reversal."""
    def fit(o: _QtEvent) -> int:
        return _qt_words_fit(rev, o)

    before = [o for o in rows if o.day < rev.day]
    own = [(o, _qt_came_before(o, rev, places)) for o in rows if o.day == rev.day]
    if not own:
        return before[-1] if settled else max(reversed(before), key=fit)
    # Which of the day's rows does not matter here (`_qt_as_latest`).
    hit, came = max(reversed(own), key=lambda x: (x[1] > -2, fit(x[0]) == 3,
                                                  fit(x[0]) > 0, x[1], fit(x[0])))
    if not before:
        return hit
    best = max(reversed(before), key=fit)
    moves = alone and all(o.clock for o, _came in own) and (
        came == -2 and told and fit(best) >= fit(hit)
        or came < 1 and (fit(best), fit(hit)) == (3, 0))
    if not settled:
        moves = came == -2 or fit(best) > fit(hit) or came < 1 and fit(best) == fit(hit)
    return best if moves else hit


def _qt_latest_pairs(ctx: QtAccountContext, contents: List[tuple],
                     meta: Dict[tuple, tuple]) -> List[Tuple[_QtEvent, _QtEvent]]:
    """(reversal, the row it cancels) of one pairing key, each the latest row
    still open up to its day, a day's rows as the files list them
    (`_qt_as_latest`)."""
    nth = {f: n for n, f in enumerate(ctx.files)}
    listed = [(ck, {f: sorted(at, key=lambda x: x[1]) for f, at in per.items()})
              for ck, per in contents]
    listed.sort(key=lambda x: min((nth[f], at[0][1]) for f, at in x[1].items()))
    evs: Tuple[List[_QtEvent], List[_QtEvent]] = ([], [])
    for ck, per in listed:
        evs[meta[ck][1]].extend(_qt_events(ck[0], ck[3], per))
    rows, reversals = (sorted(e, key=lambda e: e.day) for e in evs)
    out = []
    for rev in reversals:
        cands = [o for o in rows if o.day <= rev.day]
        if cands:
            rows.remove(cands[-1])
            out.append((rev, cands[-1]))
    return out


def _qt_as_latest(mine: List[_QtEvent], latest: List[_QtEvent]) -> List[_QtEvent]:
    """The rows of `mine`, with each day that has as many of them as `latest`
    has taken from `latest`. Only a reversal sent to another day changes
    what is booked: which of a day's equal rows goes is the latest row's rule
    (`_qt_latest_pairs`), as it decides the copies and the fill numbers the
    merge tells the others by. Another choice booked a payment twice, or lost
    one, in two downloads that meet inside the day (backlog TJ-6532)."""
    a, b = (Counter(e.day for e in x) for x in (mine, latest))
    return ([e for e in latest if a[e.day] == b[e.day]]
            + [e for e in mine if a[e.day] != b[e.day]])


def _plan_qt_reversals(ctx: QtAccountContext, helper) -> None:
    """Pair every CIL / REI / stock-dividend reversal with its original
    across ALL of the account's exports (re-audit A2-0026, A2-0280,
    A2-0281, A2-0616, A2-1055). Per file, an overlapping older download
    kept the original the newer one reversed (phantom shares), and a
    reversal whose original sat in last year's export refused the whole
    account. A row in two overlapping downloads is ONE broker row (its
    copies are counted per file, as RBC's overlap plan does); a reversal
    cancels the latest original of the same security, quantity and
    amount on or before its own date (re-audit A2-1063), or an earlier
    one the export's cells name (`_qt_reversed_row`, TJ-6532), and every
    copy of both rows drops out; a pairing they do not settle is said, where
    the other one leaves other rows booked. The original must be in the same
    broker account (`Account #`) and currency as the reversal: a USD
    reversal cancelled a CAD reinvestment of the same symbol, units and
    amount, and one account's reversal another account's (backlog TJ-0517).
    Copies are matched by the numbers' values, not their spelling: one
    download writing 10 and -100 and another 10.0000 and -100.00 gave
    two originals, and the reversal cancelled one (backlog TJ-0666)."""
    # content key -> per file: [(clock, line number)]
    copies: Dict[tuple, Dict[str, List[Tuple[str, int]]]] = {}
    meta: Dict[tuple, Tuple[tuple, bool, str]] = {}
    places: Dict[str, Dict[int, Tuple[int, int]]] = {}
    order: Dict[Tuple[str, int], int] = {}
    first: Dict[str, str] = {}           # file -> its earliest day
    helper = _quiet_resolver(ctx, helper)
    for k in ctx.files:
        rows = _read_qt_rows(Path(k))
        places[k] = _qt_places(rows)
        # In the order they happened: a newest-first file's last reversal of
        # a day took the day's first row, and the first one an earlier day's.
        for lineno, row in [x for h, b, _says in _qt_segments(rows) for x in h + b]:
            order[k, lineno] = len(order)
            posted_at = helper.parse_date(
                (row.get('Transaction Date') or '').strip(), *_DATE_FMTS)
            if posted_at is not None:
                day = posted_at.strftime('%Y-%m-%d')
                first[k] = min(first.get(k, day), day)
            kind = _qt_reversal_kind(row, helper)
            if kind is None:
                continue
            acct = (row.get('Account #') or '').strip()
            cur = (row.get('Currency') or '').strip().upper()
            ck = (kind[2], _canon_action(row.get('Action')),
                  (row.get('Symbol') or '').strip().upper(),
                  ' '.join((row.get('Description') or '').split()).upper(),
                  _qt_cell_value(row, 'Quantity'),
                  _qt_cell_value(row, 'Net Amount'), acct, cur)
            copies.setdefault(ck, {}).setdefault(k, []).append(
                (_row_clock(posted_at)[1], lineno))
            meta[ck] = (kind[0] + (acct, cur), kind[1], kind[2])
    by_key: Dict[tuple, List[tuple]] = {}
    for ck, per in copies.items():
        by_key.setdefault(meta[ck][0], []).append((ck, per))

    def when(e: _QtEvent) -> tuple:
        return e.day, e.clock, min(order[at] for at in e.lines.items())

    # The broker accounts that hold one payment: (its key, currency) -> how many.
    holders = Counter((key[:-2], key[-1]) for key in by_key)
    for key, contents in by_key.items():
        alone = holders[key[:-2], key[-1]] == 1
        told = _qt_days_told(contents, first)
        posted: Tuple[List[_QtEvent], List[_QtEvent]] = ([], [])
        for ck, per in contents:
            posted[meta[ck][1]].extend(_qt_events(ck[0], ck[3], per))
        rows, reversals = (sorted(evs, key=when) for evs in posted)

        def pairs(settled: bool) -> List[Tuple[_QtEvent, _QtEvent]]:
            left, out = list(rows), []
            for rev in reversals:
                cands = [e for e in left if e.day <= rev.day]
                if cands:                # (else unpaired: parse_file refuses it)
                    hit = _qt_reversed_row(rev, cands, places, rev.day in told,
                                           alone, settled)
                    left.remove(hit)
                    out.append((rev, hit))
            return out
        booked, latest = pairs(True), _qt_latest_pairs(ctx, contents, meta)
        gone: List[_QtEvent] = []
        for n, bucket in enumerate((ctx.rev_paired, ctx.rev_drop)):
            gone = _qt_as_latest([p[n] for p in booked], [p[n] for p in latest])
            for ev in gone:
                for f, line in ev.lines.items():
                    bucket.setdefault(f, set()).add(line)
        dropped = {at for ev in gone for at in ev.lines.items()}
        for (rev, hit), (_rev, other) in zip(booked, pairs(False)):
            # The row that went for it, where it is another of the same day.
            went = min((o for o in gone if o.day == hit.day),
                       key=lambda o: not o.lines.items() & hit.lines.items())
            gone.remove(went)
            if other.day != hit.day and not dropped & other.lines.items():
                _say_reversal_doubt(key, rev, hit._replace(lines=went.lines), other, alone)


def _say_reversal_doubt(key: tuple, rev: _QtEvent, hit: _QtEvent,
                        other: _QtEvent, alone: bool) -> None:
    """The ATTENTION for a reversal read as cancelling `hit` that could be
    of `other` (`_qt_reversed_row`)."""
    def at(ev: _QtEvent) -> str:
        f, line = next(iter(ev.lines.items()))
        return f"{shown_name(Path(f))} line {line}"
    why = ("whose Description fits it better"
           if _qt_words_fit(rev, other) > _qt_words_fit(rev, hit) else
           "as its clock is before the other's"
           if hit.day == rev.day and _NO_CLOCK < rev.clock < hit.clock else
           "and nothing in the export settles it")
    emit_line(
        f"warning: ATTENTION: {at(rev)}: the {key[0]} reversal of {rev.day} may be of "
        f"{other.day}'s row, not {hit.day}'s ({key[1]} {key[2]:g}). It is read as "
        f"cancelling the row of {hit.day} ({at(hit)}); it could be of the row of "
        f"{other.day} ({at(other)}), {why}. The cost and the gain of a sale between "
        f"them differ. Check the statement. If it reverses the row of {other.day}, "
        f"delete that row and the reversal from every export that holds them"
        + ("" if alone else ", with each broker account's rows in a file of their own")
        + ", then `tjs run`.")


def _qt_route(row, h, q: float) -> str:
    """The branch of `QuestradeBrokerage.classify` that takes a row of
    Quantity `q` (a blank read as 0, as classify reads it), in classify's
    order: 'dividend' (a chain's leg of shares, `qt_ca_leg`, whatever its
    Activity Type, an FX conversion's too; or a DIV row), 'split',
    'stock_dividend', 'transfer', 'fee', 'cil', 'reinvestment', 'trade' (a
    Buy or Sell, an expiry, an assignment or exercise), 'journal' (a BRW
    journal), or '' (an FX conversion's leg, the UNBOOKED row of units
    under a conversion's code or type, a row no branch books). The
    position plan reads a row as the branch that books it does
    (`_qt_position_event`, TJ-5900); a test holds the two to one answer."""
    act = (row.get('Activity Type') or '').strip()
    action = _canon_action(row.get('Action'))
    desc = row.get('Description') or ''
    du = desc.upper()
    if abs(q) > 1e-9 and qt_ca_leg(row):
        return 'dividend'
    if action == 'FXT' or act == 'FX conversion':
        # The non-event, or with units UNBOOKED (TJ-5902): no builder, and
        # the books hold nothing of it, so the plan counts nothing.
        return ''
    if h._is_stock_split(action, act, desc) and not h._is_cash_only(row):
        return 'split'
    if action == 'DIS' and _STK_DIV_RE.search(desc) and abs(q) > 1e-9:
        return 'stock_dividend'
    for route, code, kind in (('dividend', 'DIV', 'Dividends'),
                              ('transfer', 'TF6', 'Transfers'),
                              ('fee', 'FCH', 'Fees and rebates')):
        if action == code or act == kind:
            return route
    if qt_cil_row(row):
        return 'cil'
    if action == 'REI' or act == 'Dividend reinvestment':
        return 'reinvestment'
    if (action in ('Buy', 'Sell', 'EXP', 'ASN', 'EX') or ' - EXPIRED' in du
            or 'ASSIGNMENT' in du or 'EXERCISE' in du):
        return 'trade'
    return 'journal' if qt_journal_leg(row, q) else ''


def _qt_position_event(row, h, journal: Optional[Dict[str, Any]] = None,
                       lineno: int = 0) -> Optional[Tuple[str, str, str, float]]:
    """(broker account, listing, date, signed change in shares) of a row
    the parse books shares from, else None, each row read as the branch of
    classify that books it (`_qt_route`): a trade as `_build_trade` books
    it (`_planned_shares`: a Buy or Sell, an assignment's or exercise's
    stock leg, a right's expiry, a row an assignment's words send there
    that carries cash; an option's row no listing's), a transfer, a BRW
    journal leg (`journal`: its planned leg, _plan_qt_journals), a split,
    stock dividend or reinvestment (whose signed Quantity is the change, on
    a long or a short position), on the listing the parse books it on. A
    chain's leg is the corporate-action stage's, counted by the chain on
    the listing the stage books it on (`_plan_qt_chains`), never here.
    Unparseable cells: None (parse_file names the row). A stock leg or a
    journal leg that carried the holding across zero made a later split
    read the wrong side (TJ-4546); so did rows the plan left out though the
    parse books them: a Buy or Sell under an Activity Type other than
    Trades, a TF6 under one other than Transfers, a spin-off's units
    (TJ-5900)."""
    desc = row.get('Description') or ''
    try:
        q = parse_strict_number(row.get('Quantity'), field='Quantity',
                                allow_blank=True, blank=0.0)
    except BrokerageParseError:
        return None
    dt = h.parse_date((row.get('Transaction Date') or '').strip(),
                      *_DATE_FMTS)
    if dt is None or abs(q) < 1e-12:
        return None
    cur = (row.get('Currency') or '').strip().upper()
    route = _qt_route(row, h, q)
    listing = None
    if route == 'trade':
        shares = h._planned_shares(row, lineno)
        if shares is None:
            return None
        listing, q = shares
    elif route == 'transfer':
        try:
            if h.parse_option_from_description(desc):
                return None         # a contract, not a listing
        except BrokerageParseError:
            return None
        listing = _qt_booked_listing(row, h)    # as _parse_transfer books it
    elif route == 'journal':
        listing = ((journal or {}).get('symbol')
                   or h.apply_currency_suffix(
                       (row.get('Symbol') or '').strip().upper(), cur))
    elif route in ('split', 'stock_dividend'):
        listing = _qt_booked_listing(row, h)
    elif route == 'reinvestment':
        listing = _qt_booked_listing(row, h, rei=True)
    if not listing:
        return None
    return ((row.get('Account #') or '').strip(), listing,
            dt.strftime('%Y-%m-%d'), q)


def _qt_leg(row: Dict[str, Any], h) -> Optional[Dict[str, Any]]:
    """A chain's leg as the stage reads it (`parse_questrade_corporate_actions`):
    its day, Symbol, signed Quantity (a blank 0), Currency, words and broker
    account; None for unreadable cells (parse_file names the row)."""
    try:
        q = parse_strict_number(row.get('Quantity'), field='Quantity',
                                allow_blank=True, blank=0.0)
    except BrokerageParseError:
        return None
    dt = h.parse_date((row.get('Transaction Date') or '').strip(), *_DATE_FMTS)
    if dt is None:
        return None
    return {'date': dt.strftime('%Y-%m-%d'),
            'symbol': (row.get('Symbol') or '').strip(), 'qty': q,
            'currency': (row.get('Currency') or 'USD').strip(),
            'description': row.get('Description') or '',
            'account': (row.get('Account #') or '').strip()}


def _plan_qt_chains(ctx: QtAccountContext, h, legs: List[Dict[str, Any]],
                    traded: Dict[str, set], parents=None) -> None:
    """Each spin-off or rights chain's units in the position plan, as the
    corporate-action stage books them (backlog TJ-5900): its legs grouped
    as the stage groups them (`qt_chain_groups`), the chain's net once, on
    its first day, on the listing the stage books it on (`qt_chain_target`,
    a listing its parent decides read as the stage reads the parent:
    `qt_chain_parent` over `parents`, `qt_parents`; an internal code on
    the listing `tjs run` resolved it to, else itself). Counted when that
    is certain: one symbol among the legs (a placeholder with none joins
    it, as the stage's does), one broker account, units left (and, with no
    `parents` to read, a listing its parent does not decide). A chain of
    no units left, or of no symbol at all, the stage books nothing of (it
    says so). Any other is the stage's to split or refuse
    (`_qt_split_chain`): recorded with every listing it could be booked on
    (`unsure_chains`), so a split it could turn is refused, never read on
    a guess."""
    for rows in qt_chain_groups(legs).values():
        rows.sort(key=lambda r: (r['date'], -r['qty']))
        syms = list(dict.fromkeys(r['symbol'] for r in rows if r['symbol']))
        accts = {r['account'] for r in rows}
        net = sum(r['qty'] for r in rows)
        if not syms or (len(syms) == 1 and net <= 1e-9):
            continue
        place = None
        if len(syms) == 1 and len(accts) == 1:
            cands = qt_chain_parent(rows, parents)[2] if parents else []
            bare, cur, by_parent = qt_chain_target(
                syms[0], rows[0]['currency'], traded,
                cands[0][1].upper() if len(cands) == 1 else '')
            if parents or not by_parent:
                hit = (h._inferred_code(bare)
                       if _INTERNAL_CODE_RE.match(syms[0].upper()) else None)
                place = h.apply_currency_suffix(*(hit or (bare, cur)))
        if place:
            ctx.positions.setdefault((next(iter(accts)), place), []).append(
                (rows[0]['date'], net))
            continue
        listings: set = set()
        units = [net] if net > 1e-9 else []
        for sym in syms:
            bare = re.sub(r'\.TO$', '', sym.lstrip('.'), flags=re.IGNORECASE)
            listings |= {h.apply_currency_suffix(bare, c) for c in ('USD', 'CAD')}
            hit = h._inferred_code(bare) if _INTERNAL_CODE_RE.match(bare.upper()) else None
            if hit:
                listings.add(h.apply_currency_suffix(*hit))
            own = sum(r['qty'] for r in rows if r['symbol'] == sym)
            units += [u for u in (own, own + sum(r['qty'] for r in rows
                                                if not r['symbol'])) if u > 1e-9]
        ctx.unsure_chains.append(QtUnsureChain(
            date=rows[0]['date'], accounts=accts - {''}, listings=listings,
            units=units, desc=' '.join(rows[0]['description'].split())))


def _qt_mgr_rows(ctx: QtAccountContext, h) -> List[MgrRow]:
    """The account's `MGR` rows that no other branch of classify reads
    (`_qt_route`), for `plan_exchanges`: a row two downloads hold is one, its
    copies counted per file as the position plan counts them; one of no units
    and no cash moves nothing. A cell that cannot be read is parse_file's to
    name."""
    of: Dict[tuple, MgrRow] = {}
    at: Dict[tuple, Dict[str, List[int]]] = {}
    for k in ctx.files:
        for lineno, row in _read_qt_rows(Path(k)):
            if (_canon_action(row.get('Action')) != 'MGR'
                    or (row.get('Activity Type') or '').strip() == 'FX conversion'):
                continue
            leg = _qt_leg(row, h)
            cash = h._money_cell(row) is not None
            if leg is None or _qt_route(row, h, leg['qty']) or not (leg['qty'] or cash):
                continue
            sym = leg['symbol'].upper()
            words = ' '.join(leg['description'].split()).upper()
            listing = _qt_booked_listing(row, h) if sym else ''
            why = '' if listing else NO_SYMBOL
            try:
                if h.parse_option_from_description(leg['description']):
                    why = "an option contract's exchange is not modelled"
            except BrokerageParseError:
                why = "its Description reads as an option contract's"
            # (two downloads spell one listing ZYQ and ZYQ.TO: a trade's
            # copies join on the listing too)
            key = (leg['account'], leg['date'], listing or f'?{sym}',
                   leg['currency'].upper(), leg['qty'], words, cash)
            of.setdefault(key, MgrRow(leg['account'], leg['date'], listing or '',
                                      qt_listing_currency(row), sym, leg['qty'], words,
                                      cash, why=why))
            at.setdefault(key, {}).setdefault(k, []).append(lineno)
    return [replace(of[key], places={k: at_[i] for k, at_ in per.items() if i < len(at_)})
            for key, per in at.items() for i in range(max(map(len, per.values())))]


def qt_exchange_plan(paths, symbol_codes=None) -> ExchangePlan:
    """The share exchanges of one account's exports as the parse plans them
    (`_plan_qt_positions`), for the stage that books them (lib/corp_actions
    `_qt_exchange_events`): one plan, so a row the parse leaves to the stage
    is booked there (TJ-6644)."""
    ctx = build_qt_account_context(paths)
    _load_symbol_codes(ctx, symbol_codes)
    _plan_qt_positions(ctx, QuestradeBrokerage())
    return ctx.exchanges


def qt_row_keys(paths) -> Dict[Tuple[str, int], str]:
    """The row key of each `MGR` row of an account's exports, by its place
    (file, line): the one the parse's UNBOOKED line has (base
    `unbooked_key`), a repeated row numbered after the one before it."""
    files = list(dict.fromkeys(str(Path(p).resolve()) for p in paths))
    out: Dict[Tuple[str, int], str] = {}
    for k, name in unique_shown_names(files).items():
        seen: Dict[str, int] = {}
        for lineno, row in _read_qt_rows(Path(k)):
            if _canon_action(row.get('Action')) == 'MGR':
                cells = row_content_hash(row)
                seen[cells] = seen.get(cells, 0) + 1
                out[(k, lineno)] = row_key(k, lineno, row, seen[cells], name)
    return out


def _load_symbol_codes(ctx: QtAccountContext, symbol_codes) -> None:
    """The internal codes `tjs run` resolved from the project's other exports
    (lib/symbol_codes; `symbol_codes` its record, None for none), into `ctx`."""
    if not symbol_codes:
        return
    from taxjson.lib.symbol_codes import read_state
    st = read_state(Path(symbol_codes))
    ctx.unresolved = dict(st.get('unresolved') or {})
    h = QuestradeBrokerage()
    for code, r in sorted((st.get('resolved') or {}).items()):
        if not isinstance(r, dict) or not r.get('symbol'):
            continue
        # A ticker.map rule naming the code (any rule: a rename,
        # DELETE, DISTINCT, a dated RENAME) wins over the
        # inference — the same test `tjs run` records.
        if any(ticker_map_names(h.apply_currency_suffix(code, c))
               for c in ('USD', 'CAD', r.get('currency') or 'USD')):
            continue
        ctx.inferred[code.upper()] = r


def _plan_qt_positions(ctx: QtAccountContext, helper) -> None:
    """Each broker account's signed position per listing, over ALL of
    the account's exports, for _parse_split (a split on a short
    position debits shares; on a long one that is a reverse split). A
    row in two overlapping downloads is ONE broker row (its copies are
    counted per file, as _plan_qt_reversals does): a sale counted twice
    made a long holding read short and a 6-for-5 split 0.8 (backlog
    TJ-0664). A trade's copy is the same row as the book's id holds it
    (`_planned_copy`): two alike fills of one day in two downloads are two
    (TJ-5998), a copy spelled with another listing is one and two rows
    whose words differ by a space are two (TJ-6097). An earlier split, stock
    dividend or reinvestment moves the position too: a 2-for-1 on a short
    of 100 left it -200, not -100 (TJ-0665). Each broker account is its own position: with
    combined_broker_accounts one account's long made another's short
    split read as a reverse split (TJ-0672). A spin-off's or rights
    distribution's units are counted by the chain, as the corporate-action
    stage books them (`_plan_qt_chains`, TJ-5900)."""
    h = _quiet_resolver(ctx, helper)
    copies: Dict[tuple, Dict[str, int]] = {}
    # A chain's legs, a row two downloads hold once (`_qt_union`'s rule).
    leg_copies: Dict[tuple, Dict[str, int]] = {}
    leg_of: Dict[tuple, Dict[str, Any]] = {}
    traded: Dict[str, set] = {}
    every: List[Dict[str, Any]] = []
    for k in ctx.files:
        rows = [(n, r) for n, r in _read_qt_rows(Path(k)) if not _is_qt_header(r)]
        every += [r for _n, r in rows]
        for sym, curs in qt_traded_listings(r for _n, r in rows).items():
            traded.setdefault(sym, set()).update(curs)
        for _lineno, row in rows:
            if qt_ca_leg(row):
                leg = _qt_leg(row, h)
                if leg is not None:
                    ident = tuple(sorted((c, str(v or '').strip())
                                         for c, v in row.items() if c))
                    leg_of.setdefault(ident, leg)
                    per = leg_copies.setdefault(ident, {})
                    per[k] = per.get(k, 0) + 1
                continue
            ev = _qt_position_event(row, h, ctx.journal_legs.get((k, _lineno)),
                                    _lineno)
            if ev is None:
                continue
            # A trade by the id of the row it books (`_planned_copy`), as the
            # book keeps its copies (TJ-6097); another row by its cells.
            booked = h._planned_copy(row, _lineno)
            try:
                ck = (ev, *booked) if booked else (
                    ev, _canon_action(row.get('Action')),
                    (row.get('Symbol') or '').strip().upper(),
                    ' '.join((row.get('Description') or '').split()).upper(),
                    _qt_cell_value(row, 'Net Amount'),
                    (row.get('Currency') or '').strip().upper())
            except BrokerageParseError:
                continue
            per = copies.setdefault(ck, {})
            per[k] = per.get(k, 0) + 1
    for ck, per in copies.items():
        acct, listing, date, q = ck[0]
        ctx.positions.setdefault((acct, listing), []).extend(
            [(date, q)] * max(per.values()))
    try:
        parents = qt_parents(every)
    except BrokerageParseError:
        parents = None                  # parse_file names the row
    _plan_qt_chains(ctx, h, [dict(leg_of[i]) for i, per in leg_copies.items()
                             for _ in range(max(per.values()))], traded, parents)
    ctx.exchanges = plan_exchanges(
        _qt_mgr_rows(ctx, h),
        lambda acct, lst, day: ctx.position_on(lst, day, before=True, account=acct),
        lambda acct, lst: [day for day, _q in ctx.positions.get((acct, lst), ())])
    for ex in ctx.exchanges.exchanges:
        for acct, lst, day, q in moves(ex):
            ctx.positions.setdefault((acct, lst), []).append((day, q))
    for tl in ctx.positions.values():
        tl.sort(key=lambda e: (e[0], -e[1]))

def _plan_qt_refunds(ctx: QtAccountContext, helper) -> None:
    """Book each commission refund row (`_qt_refund_amount`) of the
    account's exports against the one trade it names, or say why none (the
    toolbox's `plan_refunds`; backlog TJ-5689). A refund is netted into a
    Buy or Sell row, whose commission is the one its builder books
    (`_planned_trade`); every other row that moves a listed position
    (`_qt_position_event`: an assignment's or an exercise's stock leg, a
    reinvested dividend, a transfer, a split) or has a Quantity or a
    Commission counts as a trade of its listing and takes none (the second
    review), a Buy or Sell row no trade is built from (one under Activity
    Type Transfers) too, named by its Activity Type. A trade booked from a
    row under a cash Activity Type (Deposits, Withdrawals, Contributions:
    no Questrade shape known) counts as a trade and takes none, said so
    (`RefundPlanRow.doubt`, TJ-5944): such a row files no trade, and
    nothing says the refund is of it. A row's currency is its Currency cell, the one its commission
    or its refund is paid in. Each row goes in as the books key it: the listing
    it is booked on (`_planned_trade`; a refund's, `_qt_booked_listing`:
    SYN and SYN.TO on a CAD row are one, TJ-0761), its `Account #`, its day
    and its content (its time, its text and money cells, as the booked
    row's id holds them; a refund row is no booked row, and its text cells
    go in squashed and in capitals, so two downloads that space or case its
    Description two ways hold one refund: the review of TJ-5689). The broker
    accounts the exports name are those of every row, a deposit's too. An
    account with no refund row plans nothing: no trade's cell is read
    here."""
    rows = [(k, lineno, row) for k in ctx.files
            for lineno, row in _read_qt_rows(Path(k)) if not _is_qt_header(row)]
    if not any(_qt_refund_amount(row) is not None for _k, _line, row in rows):
        return
    h = _quiet_resolver(ctx, helper)
    plan: Dict[bool, List[RefundPlanRow]] = {True: [], False: []}
    # (file, line) of a trade -> the commission it books, what it is
    trade_of: Dict[Tuple[str, int], Tuple[float, str]] = {}
    for k, lineno, row in rows:
        action = _canon_action(row.get('Action'))
        amount = _qt_refund_amount(row)
        dt = h.parse_date((row.get('Transaction Date') or '').strip(),
                          *_DATE_FMTS)
        if dt is None:
            continue
        text = [row.get('Description') or '', row.get('Settlement Date') or '']
        if amount is not None:          # a refund's copies: squashed, case-blind
            text = [' '.join(t.split()).upper() for t in text]
        try:
            ident = (dt.strftime("%H:%M:%S"), action, *text,
                     (row.get('Currency') or '').strip().upper(),
                     *(_qt_cell_value(row, c) for c in (
                         'Quantity', 'Price', 'Gross Amount', 'Commission',
                         'Net Amount')))
        except BrokerageParseError:
            continue                     # parse_file names the cell
        plain = amount is None and action in ('Buy', 'Sell')
        if not (plain or amount is not None
                or abs(ident[5]) > 1e-9 or abs(ident[8]) >= 0.005):
            continue                     # neither shares nor a commission
        named, day = _qt_booked_listing(row, h) or '', dt.strftime("%Y-%m-%d")
        moved = None if plain or amount is not None else _qt_position_event(row, h)
        traded = h._planned_trade(row, lineno) if plain else None
        comm, listing = traded or (0.0, moved[1] if moved else named)
        trade_of[(k, lineno)] = (comm or 0.0, f"{day} {action} {ident[5]:g} "
                                 f"{(row.get('Symbol') or '').strip().upper()}")
        atype = (row.get('Activity Type') or '').strip()
        plan[amount is not None].append(RefundPlanRow(
            (k, lineno), k, (row.get('Account #') or '').strip(), named, day,
            ident, listing, (), amount or 0.0, ident[4],
            f"{shown_name(Path(k))} line {lineno}",
            '' if traded or amount is not None
            else f"action {(row.get('Action') or '').strip() or '?'}"
            + (f" under Activity Type {atype}" if plain and atype else ''),
            f"a {action} under the cash Activity Type {atype}"
            if traded and atype in _QT_CASH_MOVE_TYPES else ''))
    folds, booked, unmatched = plan_refunds(
        plan[True], plan[False], lambda key: trade_of[key][0],
        {(row.get('Account #') or '').strip() for _k, _line, row in rows})
    ctx.trade_refunds.update(folds)
    ctx.refund_unmatched.update(unmatched)
    for key, (f, line) in booked.items():
        ctx.refund_trade[key] = (shown_name(Path(f)), line, trade_of[(f, line)][1])


def _detect_qt_ticker_changes(ctx: QtAccountContext, by_name, where) -> None:
    """A ticker change with no corporate-action row (audit S062-06 /
    S063-12): the old symbol stops with shares still open and a symbol
    with the same Description and currency goes SHORT by no more than
    those shares — its first row a sale, or a buy followed by a larger
    sale (re-audit A2-0099). As exported that is a stranded long and a
    short, and the year's gain drops out. The export has no CUSIP, so
    this is not certain enough to merge silently: an ATTENTION line (on
    the run console, re-audit A2-0279) with the ticker.map line first."""
    for (key, _cur), listings in sorted(by_name.items()):
        if len(listings) < 2:
            continue
        for a in sorted(listings):
            for b in sorted(listings):
                ta, tb = ctx.timelines.get(a), ctx.timelines.get(b)
                reach = None if a == b else rename_reach(ta, tb)
                if reach is None:
                    continue
                open_a, low, when, first_b = reach
                if ticker_map_joins(a, b):
                    continue    # ticker.map already pools them (A2-1056)
                if {a, b} <= ctx.mgr_listings:
                    continue    # its own rows say it: an exchange (TJ-6644)
                declared = declared_rename_where(a, b)
                if declared:
                    # A .tt RENAME line already books it: a note.
                    ctx.messages.append(answered_rename_note(
                        where.get(b, '?'), "Questrade", a, b, declared))
                    continue
                how = rename_how(tb[0][0], low, when, first_b)
                ctx.messages.append(
                    f"warning: ATTENTION: {where.get(b, '?')}: Questrade "
                    f"symbol {a} looks renamed to {b} — if they are one "
                    f"security, add to a .tt file of this account:  "
                    f"RENAME {tb[0][0]} {a} {b}  — {a} "
                    f"stops on {ta[-1][0]} with {open_a:g} share(s) still "
                    f"open, and {b} (same Description {key!r}) {how}. "
                    f"That looks like a ticker change booked without a "
                    f"corporate-action row: as exported it is a stranded "
                    f"long {a} and a short {b} (the sale's gain drops "
                    f"out).")


def _row_clock(dt) -> Tuple[str, str]:
    """(date, time) of a row's Transaction Date: the row's own clock, the
    one rule for every row kind (TJ-2381, TJ-5017). The export stamps most
    rows midnight, so a day's rows tie and keep the file's order
    (CA-DATE-14 / US-DATE-13); a stock dividend, a cash in lieu, a
    reinvestment or an interest row stamped a fixed 09:30:00 sorted after
    a trade, a journal or a transfer listed below it. A return of capital
    alone keeps 09:30:00 (`tx_roc_adjust`, the ruling on TJ-5018)."""
    return dt.strftime('%Y-%m-%d'), dt.strftime('%H:%M:%S')


_REINVESTED_CREDITS = ('DIVIDEND', 'DIVIDEND_IN_LIEU')
_NO_CLOCK = '00:00:00'      # the export's midnight: a row with no clock
_ROC_STAMP = '09:30:00'     # base.tx_roc_adjust's fixed time


def _pays_reinvestment(row: Dict[str, Any], rei: Dict[str, Any]) -> bool:
    """`row` is a credit of the reinvestment's day that can pay it: a
    dividend or a payment in lieu of its security, a return of capital of
    its security (an ADJUST of type roc: cash received lowers the cost, a
    negative amount), or an interest credit, in its currency."""
    if row is rei or (row.get('date'), row.get('currency')) != (
            rei.get('date'), rei.get('currency')):
        return False
    action, net = row.get('action'), row.get('net_amount') or 0.0
    if action == 'INTEREST':
        return net > 0
    if row.get('symbol') != rei.get('symbol'):
        return False
    if action == 'ADJUST':
        return row.get('type') == 'roc' and net < 0
    return action in _REINVESTED_CREDITS and net > 0


def _credits_before_reinvestments(transactions: List[Dict[str, Any]],
                                  reinvestments: set) -> None:
    """A reinvestment is the dependent leg of the distribution that pays
    it: in place, it is ordered after the credits of its day that can
    (`_pays_reinvestment`) and share its clock, and after a return of
    capital's stamp (the owner's rulings on TJ-5265). A credit at the reinvestment's own clock but listed after it
    is moved just before it: rows at one moment keep the emitted order in
    every stage (CA-DATE-14 / US-DATE-13), the cash ledgers' walks too
    (bin/taxjson_fx_cash build_ledger, lib/fx_cash_v2). A return of
    capital is stamped 09:30:00 by every importer (`tx_roc_adjust`), a
    convention, not a clock: a reinvestment it pays that has no clock of
    its own (the export's midnight) takes that stamp, since a
    reinvestment cannot come before the cash that pays it. No real clock
    is lent or changed: a reinvestment with a clock of its own keeps it,
    and a credit at a later real clock stays where its clock puts it. At a fixed 09:30:00 the
    reinvestment followed every credit of its day; at its own clock an
    export listing the REI row first, or paying it by a return of
    capital, overdrew the cash (the review of TJ-5017). Neither row
    touches the other's figure: a credit moves no position and the
    purchase no income."""
    i = 0
    while i < len(transactions):
        r = transactions[i]
        i += 1
        if id(r) not in reinvestments:
            continue
        if r.get('time') == _NO_CLOCK and any(
                t.get('action') == 'ADJUST' and t.get('time') == _ROC_STAMP
                and _pays_reinvestment(t, r) for t in transactions):
            r['time'] = _ROC_STAMP
        late = [j for j in range(i, len(transactions))
                if transactions[j].get('time') == r.get('time')
                and _pays_reinvestment(transactions[j], r)]
        credits = [transactions[j] for j in late]
        for j in reversed(late):
            del transactions[j]
        transactions[i - 1:i - 1] = credits
        i += len(credits)


def _qt_segments(rows) -> List[Tuple[List[tuple], List[tuple], str]]:
    """(the header row that opens it, its rows in the order they happened,
    what its dates say) of each header-delimited segment of `rows`: a
    'newest' first one is read bottom-up, an 'oldest' first one as it is, and
    so is one of 'one day' or whose dates go both 'ways'."""
    segs: List[List[tuple]] = [[]]
    for item in rows:
        if _is_qt_header(item[1]):
            segs.append([item])          # the header opens a segment
        else:
            segs[-1].append(item)
    out = []
    for seg in segs:
        head = [x for x in seg[:1] if _is_qt_header(x[1])]
        body = seg[len(head):]
        dates = [BaseBrokerage.parse_date(
            (r.get('Transaction Date') or '')[:10], '%Y-%m-%d')
            for _, r in body]
        ds = [d for d in dates if d]
        newest = BaseBrokerage.newest_first(dates)
        out.append((head, body[::-1] if newest else body,
                    'newest' if newest else
                    'ways' if any(a > b for a, b in zip(ds, ds[1:])) else
                    'oldest' if len(set(ds)) > 1 else 'one day'))
    return out


def _qt_places(rows) -> Dict[int, Tuple[int, int]]:
    """{line: (segment, place)} of the rows of each segment that lists the
    oldest day first (`_qt_segments`): which of two rows of a day came first,
    where no clock says it (TJ-6532). A newest-first one does not tell: it is
    read bottom-up, and no export seen shows that a day's rows are too."""
    return {line: (n, i) for n, (_head, body, says) in enumerate(_qt_segments(rows))
            if says == 'oldest' for i, (line, _row) in enumerate(body)}


def _qt_real_order(path: Path, rows) -> List[tuple]:
    """Rows of one day tie (Questrade stamps 00:00:00) and keep the
    order they are emitted in (CA-DATE-14 / US-DATE-13): a
    newest-first export is read bottom-up so that order is the real
    one. Decided per header-delimited SEGMENT (re-audit A2-0100): two
    newest-first exports concatenated (the header repeated, which
    the parse accepts) went both ways over the whole file and were
    read top-down — a same-day sale replayed after its rebuy. The
    parse reads its rows through it (`_in_real_order`), and its cash
    events keep that order (`_cash_events_of_rows`; once a second
    reading of the file, which left the "not in date order" note to
    the parse, PLAN step 16 commit 9)."""
    segs = _qt_segments(rows)
    if any(says == 'ways' for _head, _body, says in segs):
        emit_line(f"note: {shown_name(path)}: rows are not in date order, "
                  f"so same-day rows keep the file's order (intra-day "
                  f"order unknown) — check a same-day sale and rebuy.")
    return [x for head, body, _says in segs for x in head + body]


class _QtShape(NamedTuple):
    """A trade row's shape (`_trade_shape`): what the money and the row
    read of it."""
    carries_cash: Any
    date: Any
    date_settle: Any
    is_assigned: Any
    is_expired: Any
    opt: Any
    qty: Any
    time: Any


class _QtMoney(NamedTuple):
    """A trade row's money (`_trade_money`): what the row reads of it."""
    comm: Any
    listing_currency: Any
    mult: Any
    net: Any
    price: Any
    size_basis: Any


class _QtRow(Row):
    """A row of the export as `read` returns it: its cells, its line,
    whether it is the header repeated; what `classify` learned for `build`
    (the action, the activity type, the description, the currency, the
    builder and, for a trade, its shape flags; the quantity a blank 0)."""
    __slots__ = ("header", "action_raw", "activity_type", "desc",
                 "currency", "is_trade", "code_expired", "code_assigned",
                 "word_assigned", "is_expired", "is_assigned", "q")

    def __init__(self, cells: Dict[str, Any], line: int, header: bool = False):
        super().__init__(cells, line)
        self.header = header
        self.action_raw = self.activity_type = self.desc = self.currency = None
        self.q = None
        self.is_trade = self.code_expired = self.code_assigned = None
        self.word_assigned = self.is_expired = self.is_assigned = None


@dataclass
class QtUnsureChain:
    """A spin-off or rights chain whose booking the position plan cannot
    place (`_plan_qt_chains`): its first day, the broker accounts of its
    legs, every listing the stage could book it on, the units it could add
    there (the whole chain's, each symbol's), and its first leg's words."""
    date: str
    accounts: set
    listings: set
    units: List[float]
    desc: str


@dataclass
class _QtParse:
    """What `read` hands the loop and the finish of one export: the file,
    and what the rows accumulate for the finish (the quantity-bearing DIS
    legs, the net-of-tax dividends, the $0 transfer-ins, the BRW journals
    and their rows, the reversal originals and the reversals, the
    stock-dividend notes). Released by `release` whatever happened."""
    path: Path
    shown: str                      # the file as the messages name it
    key: str                        # the file's key in the account context (its resolved path)
    ca_legs: List[str] = field(default_factory=list)
    # The legs of share exchanges left to the same stage, and the rows of an
    # exchange another row takes back (TJ-6644).
    mgr_legs: List[str] = field(default_factory=list)
    mgr_undone: List[str] = field(default_factory=list)
    net_of_tax: List[str] = field(default_factory=list)
    # (symbol, date, time, currency, net) of each NON-RES TAX WITHHELD row,
    # and of those that take money out (TJ-6535).
    net_credits: List[tuple] = field(default_factory=list)
    tax_debits: List[tuple] = field(default_factory=list)
    no_book_value: List[str] = field(default_factory=list)
    journals: List[str] = field(default_factory=list)
    journal_txs: List[Dict[str, Any]] = field(default_factory=list)
    # CIL / REI reversals (audit R1-66): a same-code row with the signs
    # negated cancels its original. Originals by key -> list of emitted
    # leg groups; reversal rows -> (key, lineno, desc), paired at the end
    # of the parse (the export may list newest first).
    rev_originals: Dict[tuple, List[List[Dict[str, Any]]]] = field(default_factory=dict)
    reversals: List[tuple] = field(default_factory=list)
    # Stock-dividend notes, printed only for the ones a reversal does not
    # cancel (re-audit A2-1060).
    sd_notes: List[tuple] = field(default_factory=list)
    # id(original leg group) -> its line (the account-wide plan names
    # originals by line).
    orig_line: Dict[int, int] = field(default_factory=dict)
    # id(row) of each reinvestment's purchase (`_credits_before_reinvestments`).
    reinvestments: set = field(default_factory=set)


# What to do with a row the parser could not book, said once per export
# (base `say_unbooked_advice`, TJ-5663).
_QT_BOOK_IT = "book each such row by hand in a .tt file."


class QuestradeBrokerage(BaseBrokerage):
    DEFAULT_ACCOUNT = "Questrade"

    # Whether the account is TAXABLE: True / False when the caller knows
    # (`taxjson-brokerage --account-type`, which `tjs run` passes),
    # None = infer from the export's Account Type column. Only gates
    # warnings that matter in a taxable account (a dividend booked net
    # of non-resident withholding, a transfer-in with no book value).
    account_taxable: Optional[bool] = None

    # Whether a split row carries its evidence for the merge's second
    # reading (`_split_evidence`): only taxjson-brokerage
    # --split-evidence-out sets it, on its own parser (backlog TJ-5947).
    split_evidence: bool = False

    # ------------------------------------------------------------ helpers

    _qt: Optional["_QtParse"] = None    # the parse's state, None between parses

    @property
    def _qt_name(self) -> str:
        """The file as the messages name it: the parse's; '' between
        parses (a bare parser's option parse names nothing)."""
        return self._qt.shown if self._qt is not None else ''

    def _where_name(self) -> str:
        return self._qt_name

    def _where(self, lineno: int) -> str:
        return f"{self._qt_name} line {lineno}"

    def _num(self, row: Dict[str, Any], col: str, lineno: int) -> float:
        """A REQUIRED numeric cell, parsed strictly (see
        base.parse_strict_number): garbage or a blank is an error, never
        0."""
        return parse_strict_number(row.get(col), field=col,
                                   where=self._where(lineno))

    def _date(self, row: Dict[str, Any], col: str, lineno: int,
              required: bool = True):
        """A date cell in any shape Questrade exports reach us in (see
        _DATE_FMTS). A blank optional cell -> None; a cell that is
        present but unparseable is an ERROR — it used to fall through
        verbatim into `date` (or silently to a computed settlement)."""
        raw = (row.get(col) or '').strip()
        if not raw:
            if required:
                raise BrokerageParseError(
                    f"{self._where(lineno)}: required {col} is blank")
            return None
        dt = self.parse_date(raw, *_DATE_FMTS)
        if dt is None:
            raise BrokerageParseError(
                f"{self._where(lineno)}: {col} {raw!r} is not a date this "
                f"parser reads (YYYY-MM-DD[ HH:MM:SS[ AM|PM]]) — refusing "
                f"to guess")
        return dt

    def _currency(self, row: Dict[str, Any], lineno: int) -> str:
        cur = (row.get('Currency') or '').strip()
        if not cur:
            raise BrokerageParseError(
                f"{self._where(lineno)}: blank Currency — the suffix and "
                f"the FX rate both depend on it; refusing to assume USD")
        # A currency code is case-blind: 'usd' became the suffix .usd,
        # a pool apart from SAMPLE.US (audit S055-17).
        return cur.upper()

    def _is_taxable(self) -> Optional[bool]:
        if self.account_taxable is not None:
            return self.account_taxable
        return self._qt_taxable_hint

    def apply_currency_suffix(self, symbol: str, currency: str) -> str:
        """Questrade names the LISTING in the symbol: SAMPLZ.TO is a TSX
        listing and a bare symbol a US one. A .TO symbol keeps .TO
        whatever currency the row settled in — SAMPLF.U.TO / XUS.U.TO trade
        on the TSX in USD and became SAMPLF.U.US, a separate pool from the
        same units at RBC or IB (which a JOURNAL rule then never met),
        and a US-looking symbol on the T1135 (audit R1-68; the generic
        importer's R1-122). Anything else follows the base rule."""
        sym = (symbol or '').strip().replace(' ', '.')
        if sym.upper().endswith('.TO') and len(sym) > 3:
            return canonical_ca_listing(sym, 'CAD')
        return super().apply_currency_suffix(symbol, currency)

    def parse_option_from_description(self, desc):
        # A strike only partly read ('2,50' as 2) is refused (A2-1041).
        return self.strict_option_from_description(desc)

    @classmethod
    def prepare_files(cls, paths, symbol_codes=None, *, tax_year=None, combined=False,
                      taxable=None, project=None) -> QtAccountContext:
        """Read ALL of one account's Questrade exports once and build the
        identity maps every per-file parse shares (description ->
        traded symbol, a symbol's listing currency, position timelines).
        Account-level warnings print here, once. `symbol_codes`: the
        record `tjs run` wrote (lib/symbol_codes) — the internal
        codes it resolved from the project's other exports, listed in
        ONE note."""
        ctx = build_qt_account_context(list(paths), helper=cls())
        _load_symbol_codes(ctx, symbol_codes)
        ctx.add_codes_note()
        ctx.emit()
        return ctx

    # Set by taxjson-brokerage (see `prepare_files`); None = this file alone.
    account_context: Optional[QtAccountContext] = None

    def _unbooked(self, row: Dict[str, Any], lineno: int, msg: str,
                  label: str, advice: str = _QT_BOOK_IT) -> Outcome:
        """A real row the parser could not book: `tjs run` echoes
        the UNBOOKED prefix to the console and `run --strict` refuses
        to publish (the old skip note reached only the .sum banner).
        The line names the row by its key (`row` its cells as read:
        base `unbooked`), which a .tt line that books it by hand carries
        (TJ-5652); `msg` says its facts (what it moves, its symbol) and
        why it is not booked, after the row's date, and `advice` what to
        do, once per file (TJ-5663). The row's answer, the reported class
        under `label`: counted, and not listed again in the skip summary,
        which the warning would repeat (TJ-2377, TJ-2401)."""
        if self._qt is None:
            # A plan's quiet resolver (`_quiet_resolver`: `_planned_shares`
            # reads a row as its builder would): the parse says it, once.
            return Outcome.reported(label)
        day = (row.get('Transaction Date') or '').strip().split(' ')[0]
        self.unbooked(self._qt.path, lineno, row,
                      f"{day or '?'} {msg}", advice=advice)
        return Outcome.reported(label)

    @staticmethod
    def _money_cell(row: Dict[str, Any]) -> Optional[Tuple[str, Optional[float], str]]:
        """(column, amount, the cell as written) of the row's first money
        cell (`_QT_MONEY_COLUMNS`) that is not 0, the amount None for a cell
        that is no number; None when each is 0 or blank. A cell that cannot
        be read counts as money, as RBC, the generic importer and Coinbase
        count one: never taken for a row that moves nothing."""
        for col in _QT_MONEY_COLUMNS:
            raw = row.get(col)
            try:
                v = parse_strict_number(raw, field=col, allow_blank=True, blank=0.0)
            except (ValueError, BrokerageParseError):
                return col, None, str(raw or '').strip()
            if abs(v) >= 0.005:
                return col, v, str(raw or '').strip()
        return None

    @staticmethod
    def _net_alone(row: Dict[str, Any], reason: str) -> str:
        """`reason` (why a non-event may carry money) when the row's Gross
        Amount and Commission are 0 or blank, else '': the reasons speak
        of the Net Amount (a deposit's cash) or of units (a chain's leg),
        and a commission or a gross beside them is cash nothing accounts
        for, so the template takes the row as UNBOOKED (the review of
        TJ-5668)."""
        other = carried_text((col, row.get(col), False)
                             for col in ('Gross Amount', 'Commission'))
        return "" if other else reason

    def money_of(self, r) -> str:
        """What the row carries (the template's money rule, TJ-5668): its
        Quantity and each money cell that is not 0 (`_QT_MONEY_COLUMNS`,
        the cells `_money_cell` reads), after its day, action and symbol;
        '' for the header repeated."""
        if r.header:
            return ""
        row = r.cells
        # Each cell that is not 0, so the line names the one no reason
        # covers (a deposit's Commission beside its Net Amount).
        carried = ", ".join(x for x in [carried_text((("Quantity", row.get('Quantity'), True),))] + [
            carried_text(((col, row.get(col), False),)) for col in _QT_MONEY_COLUMNS] if x)
        if not carried:
            return ""
        facts = " ".join(x for x in (
            (row.get('Transaction Date') or '').strip().split(' ')[0],
            f"action {_canon_action(row.get('Action')) or '?'!r}",
            (row.get('Symbol') or '').strip()) if x)
        return f"{facts} {carried}"

    def _not_booked(self, r, why: str, label: str,
                    left: str = "NOT booked") -> Outcome:
        """A row no branch books (`why` says what it is): UNBOOKED when it
        moves a quantity or carries money in any money cell (`_money_cell`),
        so `tjs run` shows it and `run --strict` refuses it; a skip only
        when it moves nothing. A row of cash and no quantity was a plain
        skip, said in work/*.diag and the .sum alone, whatever it paid
        (TJ-5614). `left`: what of a row that moves a quantity is not
        booked (an FX conversion's cash is still read)."""
        row, lineno, desc = r.cells, r.line, r.desc
        sym = (row.get('Symbol') or '').strip()
        act = f"action {r.action_raw or '?'!r}"
        if abs(r.q or 0.0) > 1e-9:
            return self._unbooked(
                row, lineno, f"{act} moves {r.q:g} {sym or '?'} ({desc[:60]!r}): "
                f"{why} — {left}.", label)
        money = self._money_cell(row)
        if money is None:
            return Outcome.skip(label)
        col, v, raw = money
        what = (f"has {col} {raw!r} (not a number)" if v is None
                else f"carries {M.shown(v, 2):,.2f} {r.currency} ({col})")
        return self._unbooked(
            row, lineno, f"{act}{' for ' + sym if sym else ''} {what} and no "
            f"quantity ({desc[:60]!r}): {why} — NOT booked.", label)

    def _zero_net_with_money(self, r, kind: str) -> Optional[Outcome]:
        """A dividend, fee, interest or reinvestment row (`kind`) whose Net
        Amount, the cell its branch books, is 0 (a reinvestment's units 0
        too): UNBOOKED (`_not_booked`) when another
        money cell is not (a Gross Amount, a Commission: `_money_cell`),
        None when the row carries no money (the branch's quiet non-event).
        Those branches tested the Net Amount alone, so such a row was a
        non-event whatever its other cells said (TJ-5614)."""
        if self._money_cell(r.cells) is None:
            return None
        return self._not_booked(
            r, f"the {kind} branch books the Net Amount, which is 0",
            f"{kind} row with money and a Net Amount of 0")

    def _in_real_order(self, path: Path, rows) -> List[tuple]:
        """Rows in the order they happened: `_qt_real_order`."""
        return _qt_real_order(path, rows)

    def _check_account_mix(self, path: Path, cells) -> None:
        """One export holding rows of SEVERAL Questrade accounts (re-audit
        A2-0025): every row is booked to the one taxjson account the file
        sits in. A registered plan's rows (Account Type TFSA/RRSP/...)
        in a TAXABLE account — or a taxable account's rows in a
        registered one — put the wrong trades in the books: refused.
        Any other mix (two taxable accounts) is booked as one and said
        on the console.

        The same holds ACROSS the account's exports (backlog TJ-0527):
        the TFSA's rows in a file of their own beside the margin
        account's were booked unchecked. The account's exports of ONE
        Questrade account whose own Account Type contradicts the taxjson
        account (a LIRA export in a taxable folder, a margin export in a
        sheltered one) are booked as the folder says, with an ATTENTION
        line (backlog TJ-0477): they were booked with no word."""
        ctx = self._ctx
        if ctx is not None and not ctx.plans_checked:
            ctx.plans_checked = True
            # One Questrade account, or several no one export holds all
            # of (an export holding them all is checked below): base.py.
            check_account_plans_across(self, ctx.files, ctx.plan_types,
                                       ctx.plan_files, broker="Questrade",
                                       column="Account Type")
        accts: Dict[str, set] = {}
        for r in cells:
            a = (r.get('Account #') or '').strip()
            if a:
                accts.setdefault(a, set()).add(
                    (r.get('Account Type') or '').strip())
        if len(accts) > 1:
            check_account_plans(self, shown_name(path), accts,
                                "the export holds", broker="Questrade",
                                column="Account Type")

    def _listing_currency(self, sym: str, currency: str) -> str:
        """The currency whose suffix a real (non-code) symbol takes: a
        symbol with no Canadian venue suffix that the account trades in
        exactly ONE listing currency keeps that listing — a USD stock
        bought from the CAD side (EXCHANGE RATE) paid a CAD dividend or
        ROC that landed on a phantom .TO pool (audit R1-68)."""
        if canonical_ca_listing(sym, currency) is not None:
            return currency
        curs = self._ctx.sym_curs.get(sym.upper()) if self._ctx else None
        if curs and len(curs) == 1:
            return next(iter(curs))
        return currency

    def _inferred_code(self, sym: str) -> Optional[Tuple[str, str]]:
        """(listing, currency) `tjs run` inferred for internal code
        `sym` from the project's other exports (lib/symbol_codes), or
        None."""
        r = self._ctx.inferred.get((sym or '').upper()) if self._ctx \
            else None
        if not r:
            return None
        return str(r['symbol']), str(r.get('currency') or '')

    def _journal_code(self, sym: str) -> Optional[Tuple[str, str]]:
        """(listing, currency) a BRW journal leg of the account names
        for internal code `sym` (_plan_qt_journals), or None."""
        r = self._ctx.journal_codes.get((sym or '').upper()) if self._ctx \
            else None
        return (str(r['symbol']), str(r['currency'])) if r else None

    def _rei_listing(self, row: Dict[str, Any], sym: str, cur: str
                     ) -> Tuple[str, str]:
        """(symbol, suffix currency) of a reinvestment (REI) row: a DRIP
        buys units of a position the account already holds, so a bare
        ticker on the other currency's row (Questrade pays a TSX
        stock's dividend on the USD side: `QZP` on a USD row) is the
        listing the account trades under the same name — as the dotted
        dividend it reinvests binds — not the row currency's (QZP.US: a
        listing no market may have, or another company's). Only when
        the account trades exactly ONE listing of that name, on the same
        root, and not the row currency's (GitHub issue #3)."""
        from taxjson.lib.cross_listings import listing_root
        own = self.apply_currency_suffix(sym, cur)
        cands = self._ctx.key_candidates(
            _get_desc_key(row.get('Description') or '')) if self._ctx \
            else set()
        listings = {self.apply_currency_suffix(s, c): (s, c)
                    for s, c in cands}
        if own in listings or len(listings) != 1:
            return sym, cur
        (lst, (s, c)), = listings.items()
        if listing_root(lst) != listing_root(own):
            return sym, cur
        return s, c

    def _resolve_symbol(self, row: Dict[str, Any], currency: str,
                        lineno: Optional[int] = None, rei: bool = False,
                        quiet: bool = False):
        """(symbol, suffix currency) for a non-trade row. Questrade
        writes some rows under an internal code (S098765, a TF6's
        R123456) or a dotted dividend code (.SAMPLP for an issuer held as
        SAMPLQ on the NYSE); ONLY those are rebound to the traded symbol
        of the same security (matched on the description, in ANY of
        the account's exports). A real ticker is kept: first-match-wins
        used to rebind, e.g., an FTN.PR dividend onto FTN.PRA because
        both share a description. A description that maps to several
        symbols is never guessed, and an internal code nothing resolves
        is said out loud (a ticker.map GLOBAL line fixes it). `quiet`
        (the account context's plans, which read every row before the
        parse does): the same answer, with no warning and no state."""
        raw = (row.get('Symbol') or '').strip().upper()
        sym = raw.lstrip('.')
        code_like = (not sym or bool(_INTERNAL_CODE_RE.match(sym))
                     or raw.startswith('.'))
        cands = self._ctx.key_candidates(
            _get_desc_key(row.get('Description') or ''),
            transfer_row=((row.get('Activity Type') or '').strip()
                          == 'Transfers'))
        if not code_like:
            cur = self._listing_currency(sym, currency)
            if rei:
                # A reinvestment buys the account's held listing
                # (_rei_listing).
                bound = self._rei_listing(row, sym, cur)
                if bound != (sym, cur):
                    return bound
            own = self.apply_currency_suffix(sym, cur)
            others = sorted({self.apply_currency_suffix(s, c)
                             for s, c in cands} - {own})
            if quiet or all(ticker_map_joins(own, o) for o in others):
                others = []     # ticker.map already folds them (A2-1056)
            if others:
                key = (own, tuple(others))
                if key not in self._ambiguous_warned:
                    self._ambiguous_warned.add(key)
                    # On the run's console where the books keep the two
                    # apart (pipeline/diagnostics `echo_unjoined_listings`,
                    # which reads this line: TJ-6315): a transfer journal
                    # can join them after the parse.
                    emit_line(f"warning: {self._qt_name}: {sym!r} is booked "
                          f"under its own symbol, {own}, but the same security "
                          f"({(row.get('Description') or '')[:50]!r}) "
                          f"trades as {', '.join(others)} — if they are "
                          f"one security and ticker.map does not already "
                          f"fold them, add a ticker.map rule.")
            return sym, cur
        # A code a BRW journal leg of the same name in the same account
        # names (_plan_qt_journals): that leg's line, in its currency.
        _jc = self._ctx.journal_codes.get(sym)
        if _jc is not None:
            return str(_jc['symbol']), str(_jc['currency'])
        # The code-level resolution (`tjs run`, lib/symbol_codes)
        # first: one code is one security, so every row of it is booked
        # under ONE listing — a row whose own description matches
        # another listing (a warrant code's plain-worded row, the
        # common's name) does not split it (GitHub issue #4).
        inferred = (self._inferred_code(sym)
                    if _INTERNAL_CODE_RE.match(sym) else None)
        if inferred is not None:
            return inferred
        if len(cands) == 1:
            return next(iter(cands))
        if quiet:
            return sym, currency
        if len(cands) > 1:
            key = (sym, tuple(sorted(cands)))
            if ticker_map_renames(self.apply_currency_suffix(sym, currency)):
                self._ambiguous_warned.add(key)  # mapped (A2-1056)
            if key not in self._ambiguous_warned:
                self._ambiguous_warned.add(key)
                # A code of Questrade's is ATTENTION, on the run console, as
                # one nothing resolves is (below): both are booked on a pool
                # of the code's own. A dotted ticker names its own listing.
                _own = bool(sym) and not _INTERNAL_CODE_RE.match(sym)
                emit_line(f"warning: {'' if _own else 'ATTENTION: '}{self._qt_name}: "
                      f"{sym or '(blank)'!r} "
                      f"({(row.get('Description') or '')[:160]!r}) matches "
                      f"several traded symbols "
                      f"({', '.join(s for s, _ in sorted(cands))}) — not "
                      f"rebound; map it with a ticker.map rule (moot if "
                      f"ticker.map already maps it).")
        elif (_INTERNAL_CODE_RE.match(sym)
              and sym not in self._ctx.code_warned
              and not ticker_map_renames(
                  self.apply_currency_suffix(sym, currency))
              and not ticker_map_names(
                  self.apply_currency_suffix(sym, currency))):
            # A row booked under Questrade's internal code that no trade
            # or transfer in any export of the account resolves: the
            # position fragments (a ROC hits an empty pool and becomes a
            # gain; stock-dividend / DRIP / spinoff shares sit on a
            # phantom pool while the sale goes short). Loud, and a lint
            # finding (audit R1-67, S062-24, R1-3).
            # ONE line per code per account (not per file or row).
            self._ctx.code_warned.add(sym)
            where = self._where(lineno) if lineno else self._qt_name
            # Printed at parse time, before ticker.map is applied: say
            # it is moot once the line exists (audit S063-10).
            _key = self.apply_currency_suffix(sym, currency)
            _un = self._ctx.unresolved.get(sym) or {}
            _why = (f" ({_un['detail']})" if _un.get('detail') else "")
            msg = (f"{where}: {(row.get('Action') or '').strip() or '?'} "
                   f"row keeps internal symbol code {sym!r} "
                   f"({(row.get('Description') or '')[:160]!r}) — no trade "
                   f"or transfer in this account's exports resolves it, "
                   f"and no transfer or name elsewhere in the project "
                   f"identifies it{_why}. "
                   f"Unless ticker.map already maps {_key}, add "
                   f"GLOBAL {_key} "
                   f"<TICKER>.{self.apply_currency_suffix('X', currency)[2:]}"
                   f" or the position will fragment.")
            # ATTENTION: on the run console (re-audit A2-0027 — a ROC
            # on the code is a phantom gain with rc 0).
            emit_line(f"warning: ATTENTION: {msg}")
            self.lint_findings.append(msg)
        return sym, currency

    # ------------------------------------------------------------- parse

    def read(self, path: Path) -> List["_QtRow"]:
        """The account context (built for this file alone when the tool gave
        none), the rows in book order (`_in_real_order`), the taxable hint
        from the account types, the account mix checked; what the later
        phases need as `_qt`."""
        # The description -> (ticker, listing currency) map and the
        # position timelines come from ALL of the account's exports (the
        # shared context taxjson-brokerage builds via prepare_files); a
        # lone file gets a context of its own.
        path = Path(path)
        # Masked like every diagnostic (a default download name is the
        # account number).
        self._qt = _QtParse(path, shown_name(path), str(path.resolve()))
        self._ambiguous_warned: set = set()
        self.lint_findings: List[str] = []
        ctx = self.account_context
        if ctx is None or self._qt.key not in ctx.files:
            ctx = build_qt_account_context([path], helper=self)
            ctx.add_codes_note()
            ctx.emit()
        self._ctx = ctx
        ctx.plan_rows(self)
        self._desc_to_ticker = ctx.desc_to_ticker
        raw = _read_qt_rows(path, warn=True)
        # A fetch file of an older `tjs fetch`: said, never dropped
        # (backlog TJ-4955).
        _warn_blank_symbol_twins(self._qt.shown, raw)
        rows = self._in_real_order(path, raw)
        qrows = [_QtRow(row, lineno, header=_is_qt_header(row))
                 for lineno, row in rows]
        data = [r.cells for r in qrows if not r.header]    # the header repeated is no row

        # Taxable hint from the Account Type column: a registered-plan
        # marker -> sheltered; "margin"/"cash" without one -> taxable;
        # anything else ("API" from `tjs fetch`) -> unknown.
        _types = {(c.get('Account Type') or '').strip() for c in data}
        _types.discard('')
        if _types and all(plan_shelter_of(self.plans_taxed, t) for t in _types):
            self._qt_taxable_hint = False
        elif _types and all(is_taxable_account_type(self.plans_taxed, t)
                            for t in _types):
            self._qt_taxable_hint = True
        else:
            self._qt_taxable_hint = None
        self._check_account_mix(path, data)

        # Each row's broker account (`Account #`): every row emitted for
        # a CSV row carries it as `broker_account`, so cross-file dedup
        # never collapses two accounts' identical rows (audit A2-0008).
        self._qt_accounts = {(c.get('Account #') or '').strip() for c in data} - {''}
        return qrows

    def classify(self, r) -> Outcome:
        """The row's action and activity type read; the header repeated
        mid-file and an FX conversion non-events (a conversion row that
        moves units and is no chain's leg UNBOOKED, `_not_booked`:
        TJ-5902); its currency; then the
        chain by action code (the builder kept on the row for `build`):
        the stock split, the stock dividend, the dividend, the transfer,
        the fee, a commission refund (`_classify_refund`), the cash-only
        rows (a deposit or withdrawal a non-event, the interest),
        stock-lending income (unbooked), the cash in lieu,
        the reinvestment, the BRW journal, an action the parser does not
        know or a shape of a known one no branch takes (`_not_booked`:
        unbooked when it moves shares or money, else a skip), else the
        trade with its shape flags. A cash row (`_qt_cash_kind`) is
        noted for the file's cash events first, whatever the chain makes
        of it."""
        row, lineno = r.cells, r.line
        action_raw = r.action_raw = _canon_action(row.get('Action'))
        activity_type = r.activity_type = (row.get('Activity Type') or '').strip()
        desc = r.desc = row.get('Description') or ''
        if r.header:
            # The header repeated mid-file (concatenated exports).
            return Outcome.nonevent("repeated header row")
        if _qt_cash_kind(action_raw, activity_type):
            self.note_cash(r)           # its event the finish's (cash_events)
        # A chain's leg of shares is the corporate-action stage's whatever
        # its Activity Type (`qt_ca_leg`, TJ-5901): read before the FX
        # conversion's non-event, its Quantity a blank 0 as `_qt_route`
        # reads it (a leg of no units moves nothing). An FX conversion's
        # Quantity is read too: one that moves units is no conversion.
        is_fx = action_raw == 'FXT' or activity_type == 'FX conversion'
        leg = qt_ca_leg(row)
        moved = (parse_strict_number(
            row.get('Quantity'), field='Quantity', where=self._where(lineno),
            allow_blank=True, blank=0.0) or 0.0) if is_fx or leg else 0.0
        leg_of_shares = leg and abs(moved) > 1e-9
        if is_fx and not leg_of_shares:
            if abs(moved) > 1e-9:
                # Units under a conversion's code or Activity Type, and no
                # chain's leg: booked by no one, the row was the quiet
                # non-event below, `run --strict` passed (TJ-5902).
                r.q = moved
                return self._not_booked(
                    r, "an FX conversion row, and an FX conversion moves "
                    "cash, not units",
                    f"FX conversion ({action_raw or activity_type}) with units",
                    left="its units NOT booked (its cash is still read as "
                         "the conversion's, for `tjs fx-cash`)")
            # "CONVERSION - USD/CAD": the account's own cash moving
            # between denominations. Not a disposition of property
            # in this model — FX cash gains are reconstructed by
            # `tjs fx-cash` from security cash flows
            # (KNOWN_ISSUES) — so a recognized non-event, not an
            # unclassified action.
            return Outcome.nonevent(f"FX conversion "
                                    f"({action_raw or activity_type})",
                                    money_ok=_QT_FX_OK)
        currency = r.currency = self._currency(row, lineno)
        # A stock split arrives as a DIS row tagged 'Dividends' with
        # 'STK SPLIT' in the description — checked BEFORE the dividend
        # branch, which would otherwise drop it as a $0 dividend.
        if (self._is_stock_split(action_raw, activity_type, desc)
                and not self._is_cash_only(row)):
            return r.build(self._build_split)
        if (action_raw == 'DIS' and _STK_DIV_RE.search(desc)
                and abs(self._num(row, 'Quantity', lineno)) > 1e-9):
            return r.build(self._build_stock_dividend)
        if action_raw == 'DIV' or activity_type == 'Dividends' or leg_of_shares:
            return r.build(self._build_dividend)
        if action_raw == 'TF6' or activity_type == 'Transfers':
            return r.build(self._build_transfer)
        if action_raw == 'FCH' or activity_type == 'Fees and rebates':
            return r.build(self._build_fee)
        # The quantity, a blank 0, read once for the chain (the builders
        # that need it read it strictly, a blank an error, as before).
        _cash_q = r.q = parse_strict_number(
            row.get('Quantity'), field='Quantity',
            where=self._where(lineno), allow_blank=True, blank=0.0)
        _refund = _qt_refund_amount(row)
        if _refund is not None:
            # A commission refunded on a trade (TJ-5689), with a Symbol or
            # without: never the deposit its Activity Type says.
            return self._classify_refund(r, _refund)
        if abs(_cash_q) < 1e-9 and not (row.get('Symbol') or '').strip():
            if (activity_type in _QT_CASH_MOVE_TYPES
                    or action_raw in _QT_CASH_MOVE_CODES):
                return Outcome.nonevent(f"cash deposit/withdrawal "
                                        f"({action_raw or activity_type})",
                                        money_ok=self._net_alone(row, _QT_CASH_MOVE_OK))
            if action_raw == 'INT' or activity_type == 'Interest':
                return r.build(self._build_interest)
        if action_raw == 'LFJ' and abs(_cash_q) < 1e-9:
            # With a Symbol too: the cash events count it as income (a
            # FLOW) either way, and the parse dropped it without a word
            # (TJ-5614). On a Symbol row a Net Amount that is no number
            # stays the cash events' to name (the file's problem), as
            # before: the row is unbooked, the parse goes on.
            try:
                _net: Optional[float] = self._num(row, 'Net Amount', lineno)
            except BrokerageParseError:
                if not (row.get('Symbol') or '').strip():
                    raise
                _net = None
            if _net is None or abs(_net) >= 0.005:
                what = (f"{M.shown(_net, 2):,.2f} {currency}" if _net is not None
                        else f"with Net Amount {row.get('Net Amount')!r} (not a number)")
                return self._unbooked(
                    row, lineno, f"LFJ stock-lending income {what} "
                    f"({desc[:50]!r}): NOT booked.",
                    "stock-lending income (LFJ)",
                    advice="stock-lending income is not booked from the "
                           "export: take it from the slip (a T5 / "
                           "1099-MISC) and book it in a .tt file.")
        if qt_cil_row(row):
            return r.build(self._build_cil)
        if action_raw == 'REI' or activity_type == 'Dividend reinvestment':
            return r.build(self._build_reinvestment)
        r.is_trade = action_raw in ('Buy', 'Sell')
        _du = desc.upper()
        r.code_expired = action_raw == 'EXP'
        r.code_assigned = action_raw in ('ASN', 'EX')
        word_expired = ' - EXPIRED' in _du
        r.word_assigned = 'ASSIGNMENT' in _du or 'EXERCISE' in _du
        r.is_expired = r.code_expired or word_expired
        r.is_assigned = r.code_assigned or r.word_assigned
        if not (r.is_trade or r.is_expired or r.is_assigned):
            _q = r.q
            if qt_journal_leg(row, _q):
                return r.build(self._build_journal)
            if action_raw == 'MGR':
                return self._classify_mgr(r)
            # Its quantity or its money makes it UNBOOKED (TJ-5614).
            return self._not_booked(
                r, (f"not a shape of {action_raw} the parser books"
                    if action_raw in _QT_KNOWN_CODES
                    else "not an action the parser knows"),
                f"action {action_raw or activity_type or '?'!s}")
        return r.build(self._build_trade)

    def build(self, r) -> "List[Dict[str, Any]] | Outcome":
        """The builder classify chose, run; the row's account stamped on
        what it books (as the one loop stamped each row's rows)."""
        out = r.builder(r)
        acct = (r.cells.get('Account #') or '').strip()
        if acct and not isinstance(out, Outcome):
            for tx in out:
                tx.setdefault('broker_account', acct)
        for day, cash in self._ctx.trade_refunds.get((self._qt.key, r.line), ()):
            # A commission refund booked against this trade (TJ-5689): the
            # one booking every parser makes of one (a trade that built no
            # row, or was answered instead, has no commission: refused
            # there, never dropped).
            built = out if out and not isinstance(out, Outcome) else [{}]
            fold_commission_refund(built[0], cash, day, field='commission',
                                   where=self._where(r.line))
        return out

    def _classify_refund(self, r, amount: float) -> Outcome:
        """A commission refund row (`_qt_refund_amount`, the owner's ruling
        of 2026-12-05, backlog TJ-5689): one of no amount is a non-event;
        one the account's plan booked against its trade (`_plan_qt_refunds`)
        is consumed, with a note naming that trade, whose row carries it
        (`build`); any other is UNBOOKED with its key and why no trade took
        it, never income and never a silent cash move, and the file's cash
        events hold its cash as a FLOW. Either way the row's cash event is
        marked `refund` (`_cash_events_of_rows`)."""
        row, lineno = r.cells, r.line
        if abs(amount) < 0.005:
            return Outcome.nonevent("commission refund of no amount")
        hit = self._ctx.refund_trade.get((self._qt.key, lineno))
        day = (row.get('Transaction Date') or '').strip().split(' ')[0]
        if hit is not None:
            where, line, what = hit
            emit_line(
                f"note: {self._qt.shown}: line {lineno}: a commission refund "
                f"of {M.shown(amount, 2):,.2f} {r.currency} dated {day} is "
                f"booked against the trade its row names, {where} line "
                f"{line} ({what}): that trade's commission is lower by it "
                f"(a purchase costs less, a sale brings in more).")
            return Outcome.consumed()
        why = (self._ctx.refund_unmatched.get((self._qt.key, lineno))
               or "no one trade takes it")
        sym = (row.get('Symbol') or '').strip()
        return self._unbooked(
            row, lineno, f"action {r.action_raw!r} "
            f"{M.shown(amount, 2):,.2f} {r.currency}{' ' + sym if sym else ''} "
            f"({r.desc[:60]!r}): a commission refund (a trade rebate) tied to "
            f"no one trade: {why} — NOT booked.",
            "commission refund tied to no one trade (see warning)",
            advice=refund_advice(self.country))

    def _classify_mgr(self, r) -> Outcome:
        """An `MGR` row, as the account's plan has it (`plan_exchanges`,
        backlog TJ-6644): a leg of an exchange the corporate-action stage
        books, or a row another takes back, is a non-event the finish says;
        any other is UNBOOKED with the plan's reason."""
        row, at = r.cells, (self._qt.key if self._qt is not None else '', r.line)
        plan = self._ctx.exchanges
        leg = f"{(row.get('Symbol') or '').strip()} {r.q:+g}"
        if at in plan.booked:
            self._qt.mgr_legs.append(leg)
            # Says an internal code nothing resolves: the exchange is on it.
            self._resolve_symbol(row, r.currency, r.line)
            return Outcome.nonevent("MGR share-exchange leg (booked by "
                                    "taxjson-corp-actions)", money_ok=_QT_EXCHANGE_OK)
        if at in plan.cancelled:
            self._qt.mgr_undone.append(leg)
            return Outcome.nonevent("MGR row and its reversal", money_ok=_QT_EXCHANGE_OK)
        return self._not_booked(r, plan.refused.get(at, "not a shape of MGR the parser books"),
                                "action MGR")

    def _planned_trade(self, row: Dict[str, Any], lineno: int
                       ) -> Optional[Tuple[Optional[float], str]]:
        """(the commission, the listing) `_build_trade` books a Buy or Sell
        row with (its `commission` and `symbol`: `classify`, `_trade_shape`,
        `_trade_money`, `_trade_listing`), with none of the parse's state;
        None for a row no trade is built from (a Buy under Activity Type
        Transfers is a transfer), or that the parse refuses (it names the
        row). What a commission refund is held against, and the security
        its trade is keyed on, before any row is built (`_plan_qt_refunds`:
        a trade under a cash Activity Type is built, and takes none)."""
        r = _QtRow(row, lineno)
        try:
            self.classify(r)
            if r.builder != self._build_trade:
                return None
            sh = self._trade_shape(r)
            if isinstance(sh, Outcome):
                return None
            m = self._trade_money(r, sh)
            return m.comm, self._trade_listing(r, sh.opt, m.listing_currency)[0]
        except BrokerageParseError:
            return None

    def _planned_shares(self, row: Dict[str, Any], lineno: int
                        ) -> Optional[Tuple[str, float]]:
        """(the listing, the signed units) of shares `_build_trade` books
        from a row (`classify`, `_trade_shape`, `_trade_money`,
        `_trade_listing`), with none of the parse's state: a Buy or Sell,
        an assignment's or exercise's stock leg (its cash says the side), a
        right's expiry, a row an assignment's or exercise's words send there
        that carries cash. None for an option's row (a contract, not a
        listing), a row the builder books nothing from, or one the parse
        refuses (it names the row). The position plan reads a trade so
        (`_qt_position_event`): a row of shares it read on its own was left
        out (TJ-5900)."""
        r = _QtRow(row, lineno)
        try:
            self.classify(r)
            if r.builder != self._build_trade:
                return None
            sh = self._trade_shape(r)
            if isinstance(sh, Outcome) or sh.opt or abs(sh.qty) < 1e-12:
                return None
            m = self._trade_money(r, sh)
            return self._trade_listing(r, sh.opt, m.listing_currency)[0], sh.qty
        except BrokerageParseError:
            return None

    def _planned_copy(self, row: Dict[str, Any], lineno: int) -> tuple:
        """What tells a row's copy in another download from a second row
        alike, as `_build_trade` books it, with none of the parse's state:
        the id of the row it books (`_trade_tx`; model/transaction
        `compute_id`), which the book keeps one of per copy (its date, clock
        and settlement day, its listing, price, net and gross, its words as
        written). () for a row no trade is built from (a transfer or a split
        books none of these cells as written) or one the parse refuses (it
        names the row): its copies keep the plans' cells. The position plan
        (`_plan_qt_positions`) and the rename hint's timelines
        (`build_qt_account_context`) key copies so: two alike fills of one
        day, one in each of two downloads, were one row to them while the
        books kept both (backlog TJ-5998); a copy spelled with another
        listing was another row, and two rows whose words differ by a space
        one (TJ-6097)."""
        r = _QtRow(row, lineno)
        try:
            self.classify(r)
            if r.builder != self._build_trade:
                return ()
            sh = self._trade_shape(r)
            if isinstance(sh, Outcome):
                return ()
            tx = self._trade_tx(r, sh)
        except BrokerageParseError:
            return ()
        return (TaxTransaction(**{k: v for k, v in tx.items() if k in _TX_FIELDS}).id,)

    @builds("split")
    def _build_split(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A stock split (a DIS row tagged 'Dividends' with 'STK SPLIT' in
        the description, checked before the dividend branch, which would
        drop it as a $0 dividend): booked, or a skip noted as unbooked."""
        row, lineno, desc = r.cells, r.line, r.desc
        currency = r.currency
        net = parse_strict_number(row.get('Net Amount'), field='Net Amount',
                                  where=self._where(lineno), allow_blank=True,
                                  blank=0.0) or 0.0
        if abs(net) > 0.005:
            # Shares and cash on one split row: the cash was dropped
            # without a word (TJ-4548; R1-72 refuses the stock dividend's).
            raise BrokerageParseError(
                f"{self._where(lineno)}: a stock-split DIS row carries both a "
                f"quantity ({self._num(row, 'Quantity', lineno):g}) and cash "
                f"({M.shown(net, 2):,.2f}; {desc[:50]!r}) — refusing to guess "
                f"what the cash is. Split it into a share row at Net Amount "
                f"0.00 and a cash row of what the cash is (a DIV row for a "
                f"dividend), or book it in a .tt file.")
        tx = self._parse_split(row, currency, desc, lineno)
        if isinstance(tx, str):
            return self._unbooked(row, lineno, tx,
                                  "stock split whose side the exports do not tell "
                                  "(see warning)",
                                  advice="book the split by hand as a .tt SPLIT, "
                                         "at the ratio of the holding's side "
                                         "(the warning names both).")
        if tx:
            return [tx]
        else:
            return self._unbooked(row, lineno, f"{r.action_raw or '?'} "
                                  f"{(row.get('Symbol') or '').strip() or '?'}"
                                  f" stock-split row not understood "
                                  f"({desc[:60]!r}): NOT booked.",
                                  "stock-split row not understood (see warning)",
                                  advice="a stock split not booked leaves the "
                                         "position's share count wrong: book "
                                         "it as a .tt SPLIT.")

    @builds("stock_dividend")
    def _build_stock_dividend(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A stock-dividend DIS row (shares, no cash): the shares at $0 as a
        stock-dividend event, its reversal recorded for the pairing after
        the loop (consumed, nothing booked)."""
        st = self._qt
        row, lineno, desc = r.cells, r.line, r.desc
        currency = r.currency
        rev_originals, reversals, sd_notes = st.rev_originals, st.reversals, st.sd_notes
        qty = self._num(row, 'Quantity', lineno)
        net_sd = parse_strict_number(
            row.get('Net Amount'), field='Net Amount',
            where=self._where(lineno), allow_blank=True, blank=0.0)
        if abs(net_sd) > 0.005:
            # Shares AND cash on one row (audit R1-72): booking
            # the shares dropped the cash.
            raise BrokerageParseError(
                f"{self._where(lineno)}: a stock-dividend DIS row "
                f"carries both a quantity ({qty:g}) and cash "
                f"({M.shown(net_sd, 2):,.2f}; {desc[:50]!r}) — refusing to "
                f"guess which part is the dividend. Split it into "
                f"a share row and a cash row, or book it in a .tt "
                f"file.")
        date, time = _row_clock(self._date(row, 'Transaction Date', lineno))
        sym_raw, scur = self._resolve_symbol(row, currency, lineno)
        sym = self.apply_currency_suffix(sym_raw, scur)
        sd_key = ('STK DIV', sym, M.units(abs(qty), 6), 0.0)
        if qty < 0:
            # A negated STK DIV row is Questrade REVERSING a
            # stock dividend: it cancels the original (paired at
            # the end of the parse). It used to be counted as
            # consumed and dropped, leaving phantom shares that
            # diluted the ACB (audit R1-65).
            reversals.append((sd_key, lineno, desc))
            return []
        sd_tx = {
            'action': 'BUYSELL',
            'date': date, 'time': time,
            'date_settle': date,
            'symbol': sym,
            'quantity': qty, 'currency': currency,
            'price': 0.0, 'net_amount': 0.0,
            'gross_amount': 0.0,
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
            'type': STOCK_DIVIDEND,
        }
        _grp = [sd_tx]
        rev_originals.setdefault(sd_key, []).append(_grp)
        self._qt.orig_line[id(_grp)] = lineno
        sd_notes.append((sd_tx,
                         f"NOTE: {sym_raw}: stock dividend of "
                         f"{qty:g} share(s) on {date} booked as a "
                         f"stock-dividend event — the gains run "
                         f"applies your country's rule to its cost "
                         f"(`tjs tax-logic`)."))
        return [sd_tx]

    @builds("dividend", "dividend_in_lieu", "roc")
    def _build_dividend(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A DIV row: a quantity-bearing DIS leg is corp-actions' (a non-event)
        or unbooked (a skip); else the dividend (`_parse_dividend`), a
        net-of-tax one noted, a book-cost adjustment a skip noted as
        unbooked, a zero-net row with money in another cell (a Gross Amount,
        a Commission) unbooked (`_zero_net_with_money`), a zero-net row of
        no money a non-event."""
        st = self._qt
        row, lineno, desc = r.cells, r.line, r.desc
        currency, action_raw = r.currency, r.action_raw
        ca_legs, net_of_tax = st.ca_legs, st.net_of_tax
        qty_col = self._num(row, 'Quantity', lineno)
        net_col = self._num(row, 'Net Amount', lineno)
        if abs(qty_col) > 1e-9 and abs(net_col) >= 1e-9:
            # Shares AND cash on one income row (audit R1-72):
            # the dividend branch booked the cash and silently
            # dropped the delivered shares.
            raise BrokerageParseError(
                f"{self._where(lineno)}: a {action_raw or 'DIS'} "
                f"row carries both a quantity ({qty_col:g}) and "
                f"cash ({M.shown(net_col, 2):,.2f}; {desc[:50]!r}) — refusing "
                f"to book the cash and drop the shares. Split it "
                f"into a share row and a cash row, or book it in "
                f"a .tt file.")
        if abs(qty_col) > 1e-9:
            # A quantity-bearing, zero-cash DIS row is a
            # CORPORATE-ACTION leg (warrant spinoff / rights
            # distribution chain: +100 / -100 / +100), not an
            # informational dividend. taxjson-corp-actions
            # books the spinoff chains (run by `tjs run`);
            # anything else is unclassified — loud.
            _sym = (row.get('Symbol') or '').strip() or '?'
            if qt_ca_leg(row):
                ca_legs.append(f"{_sym} {qty_col:+g}")
                if _INTERNAL_CODE_RE.match(_sym.upper()):
                    # Say it when nothing resolves the code
                    # (audit R1-3): the chain would book on it.
                    self._resolve_symbol(row, currency, lineno)
                # (a leg with money in another cell gets no reason: the
                # chain books its units, nothing books that cash)
                return Outcome.nonevent("DIS corporate-action leg (quantity-bearing; "
                            "booked by taxjson-corp-actions)",
                            money_ok=self._net_alone(row, _QT_CA_LEG_OK))
            elif _QT_CA_LEG_RE.search(desc):
                # A chain's words under another Action: the stage books
                # the DIS legs alone (`qt_ca_leg`), so nothing would book
                # these shares (TJ-5901).
                return self._unbooked(
                    row, lineno, f"{action_raw or '?'} moves {qty_col:g} "
                    f"{_sym} with no cash ({desc[:60]!r}): a spin-off or "
                    f"rights leg under Action {action_raw or '?'}, not DIS: "
                    f"the corporate-action stage books the DIS legs of a "
                    f"chain alone — NOT booked.",
                    f"spin-off or rights leg under Action "
                    f"{action_raw or '?'} — not booked")
            else:
                return self._unbooked(
                    row, lineno, f"{action_raw or 'DIS'} moves {qty_col:g} {_sym} "
                    f"with no cash ({desc[:60]!r}): not a "
                    f"dividend, split, stock dividend or spinoff "
                    f"leg the parser knows — NOT booked.",
                    f"DIS row with a quantity and no cash "
                    f"({_sym}) — not a dividend, not booked")
        tx = self._parse_dividend(row, currency, desc, lineno)
        if tx:
            if (_NONRES_NET_RE.search(desc)
                    and tx['action'] in ('DIVIDEND',
                                         'DIVIDEND_IN_LIEU')):
                marked = (tx['symbol'] or '?', tx['date'], tx['time'], currency,
                          tx['net_amount'])
                if float(tx['net_amount']) > 0:
                    st.net_credits.append(marked)
                    net_of_tax.append(
                        f"{tx['symbol']} {tx['date']} "
                        f"{M.shown(tx['net_amount'], 2):.2f}")
                else:
                    # The tax as a row of its own, or a net dividend's
                    # reversal: the row does not say which, so it stays
                    # the negative dividend it is and is named (TJ-6535).
                    st.tax_debits.append(marked)
            return [tx]
        elif _QT_BOOK_COST_RE.search(desc):
            # A zero-cash row that STATES a book-cost change
            # (RBC's year-end ROC / notional distribution shape,
            # re-audit A2-1062): the ACB moves and nothing here
            # books it — not an informational row.
            return self._unbooked(
                row, lineno, f"{r.action_raw or '?'} "
                f"{(row.get('Symbol') or '').strip() or '?'}"
                f" book-cost adjustment with no cash "
                f"({desc[:80]!r}): NOT booked.",
                "book-cost adjustment row (see warning)",
                advice="a book-cost adjustment not booked leaves the ACB "
                       "wrong: book it as a .tt ADJUST (a return of capital "
                       "lowers the ACB, a notional distribution raises it).")
        money = self._zero_net_with_money(r, "dividend")
        if money is not None:
            return money
        # Zero-net informational row: was marked consumed
        # with nothing emitted, which the lint reconciled
        # but the skip summary never showed.
        return Outcome.nonevent("zero-net dividend row "
                                "(informational)")

    @builds("transfer")
    def _build_transfer(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A TF6 row (`_parse_transfer`): a transfer-in at $0 noted; a
        cash-only journal a non-event."""
        st = self._qt
        row, lineno, currency = r.cells, r.line, r.currency
        no_book_value = st.no_book_value
        tx = self._parse_transfer(row, currency, lineno)
        if tx:
            if (tx['quantity'] > 0 and not tx.get('_book_value')):
                no_book_value.append(
                    f"{tx['quantity']:g} {tx['symbol']} "
                    f"({tx['date']})")
            tx.pop('_book_value', None)
            return [tx]
        else:
            return Outcome.nonevent("cash-only transfer journal",
                                    money_ok=_QT_JOURNAL_OK)

    @builds("fee")
    def _build_fee(self, r) -> "List[Dict[str, Any]] | Outcome":
        """An FCH row (`_parse_fee`); a zero-net one with money in another
        cell unbooked (`_zero_net_with_money`), one of no money a
        non-event."""
        row, lineno, desc = r.cells, r.line, r.desc
        currency = r.currency
        tx = self._parse_fee(row, currency, desc, lineno)
        if tx:
            return [tx]
        return (self._zero_net_with_money(r, "fee")
                or Outcome.nonevent("zero-amount fee row",
                                    money_ok=_QT_FEE_COUNT_OK))

    @builds("interest")
    def _build_interest(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A cash-only INT row: the interest; a zero-net one with money in
        another cell unbooked (`_zero_net_with_money`), one of no money a
        non-event."""
        row, lineno, desc = r.cells, r.line, r.desc
        currency = r.currency
        _net = self._num(row, 'Net Amount', lineno)
        if abs(_net) < 0.005:
            return (self._zero_net_with_money(r, "interest")
                    or Outcome.nonevent("zero interest row"))
        _day, _clock = _row_clock(self._date(row, 'Transaction Date', lineno))
        return [{
            'action': 'INTEREST',
            'date': _day,
            'time': _clock,
            'date_settle': _day,
            'symbol': 'CASH', 'quantity': 0.0,
            'currency': currency, 'net_amount': _net,
            'type': 'interest',
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
        }]

    @builds("transfer")
    def _build_journal(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A BRW journal row moving units between the CAD and USD lines of
        one security: a TRANSFER leg, its pair and book value when the
        description and the account context give them."""
        st = self._qt
        row, lineno, desc = r.cells, r.line, r.desc
        currency, _q = r.currency, r.q
        journals, journal_txs, key = st.journals, st.journal_txs, st.key
        # A currency journal's leg (_plan_qt_journals): its
        # line's listing — the website export names both
        # legs by the bare symbol, and the USD leg is the
        # security's US-dollar class (SAMPLF.U.TO), not a
        # US listing. A leg with a blank Symbol takes its
        # partner's security.
        _jl = self._ctx.journal_legs.get(
            (key, lineno)) or {}
        if not (row.get('Symbol') or '').strip() and not _jl.get('symbol'):
            # Booked as a TRANSFER of symbol '' (TJ-4541); a paired
            # leg's partner names it (review round 1).
            raise BrokerageParseError(
                f"{self._where(lineno)}: a BRW journal row has no Symbol "
                f"({desc[:60]!r}, {_q:+g}) — refusing to book a move of no "
                f"security. Write the security's symbol in the cell (its "
                f"partner row names it), or book the move in a .tt file.")
        _bv = _BRW_BOOK_VALUE_RE.search(desc)
        _date = self._date(row, 'Transaction Date', lineno)
        _jtx = {
            'action': 'TRANSFER',
            'date': _date.strftime('%Y-%m-%d'),
            'time': _date.strftime('%H:%M:%S'),
            'date_settle': _date.strftime('%Y-%m-%d'),
            'symbol': _jl.get('symbol')
            or self.apply_currency_suffix(
                (row.get('Symbol') or '').strip().upper(),
                currency),
            'quantity': _q, 'currency': currency,
            'price': 0.0, 'net_amount': 0.0,
            'gross_amount': 0.0,
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
        }
        if _jl.get('pair'):
            # The pair's id: `tjs run` joins the two lines
            # as a ticker.map JOURNAL line would (Canada,
            # tax-logic CA-XLIST-03; lib/cross_listings).
            _jtx['journal_pair'] = _jl['pair']
        if _bv:
            _jtx['book_value'] = parse_strict_number(
                _bv.group(1), field='BOOK VALUE',
                where=self._where(lineno))
            _cnv = _BRW_CNV_RE.search(desc)
            if _cnv:
                _jtx['_cnv'] = desc_number(
                    _cnv.group(1), where=self._where(lineno),
                    field='CNV@ rate')
        journals.append(f"{_jtx['symbol']} {_q:+g}")
        journal_txs.append(_jtx)
        return [_jtx]

    @builds("trade")
    def _build_cil(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A CIL row (`_parse_cash_in_lieu`): the legs, or the Outcome the
        builder found (a reversal read into the pairing: consumed, nothing
        booked; no fraction or no cash: `_not_booked`, unbooked when the row
        still moves money or a quantity, else a skip)."""
        st = self._qt
        out = self._parse_cash_in_lieu(r.cells, r.currency, r.desc, r.line,
                                       st.rev_originals, st.reversals)
        if isinstance(out, Outcome) and out.kind == "skip":
            # Cash in lieu of "0" shares dropped its cash (TJ-5614). A
            # fraction with no money at all stays a skip: booked, it would
            # be the fraction bought at $0 and sold for $0.
            no_cash = abs(self._num(r.cells, 'Net Amount', r.line)) < 0.005
            return self._not_booked(
                r, ("a cash-in-lieu row with no cash in its Net Amount" if no_cash
                    else "a cash-in-lieu row whose description states no fraction "
                    "of a share above 0"), out.label)
        return out

    @builds("trade")
    def _build_reinvestment(self, r) -> "List[Dict[str, Any]] | Outcome":
        """An REI row (`_parse_reinvestment`): the reinvestment, or the Outcome
        the builder found (no shares and no Net Amount: a non-event, unbooked
        when another money cell is not 0, `_zero_net_with_money`; a reversal
        read into the pairing: consumed, nothing booked)."""
        st = self._qt
        tx = self._parse_reinvestment(r.cells, r.currency, r.desc, r.line,
                                      st.rev_originals, st.reversals)
        if isinstance(tx, Outcome):
            if tx.kind == "nonevent":
                return self._zero_net_with_money(r, "reinvestment") or tx
            return tx
        st.reinvestments.add(id(tx))
        return [tx]

    def _trade_shape(self, r) -> "_QtShape | Outcome":
        """The row's date and time, the option parsed from the description
        (none when the Symbol column names the underlying), the settle the
        export gives, the quantity, the multiplier assumed for an option,
        whether the row carries cash and what that makes of the expiry and
        assignment flags (an expiry or an option leg carrying cash refused;
        a zero-cash row that is no option leg `_not_booked`), a Buy with a
        negative quantity refused, the quantity signed."""
        row, lineno, desc = r.cells, r.line, r.desc
        action_raw, activity_type = r.action_raw, r.activity_type
        is_trade, code_expired = r.is_trade, r.code_expired
        code_assigned, word_assigned = r.code_assigned, r.word_assigned
        is_expired = r.is_expired
        dt = self._date(row, 'Transaction Date', lineno)
        date = dt.strftime("%Y-%m-%d")
        time = dt.strftime("%H:%M:%S")

        opt = self.parse_option_from_description(desc)
        _sym_col = (row.get('Symbol') or '').strip().upper()
        if opt and _sym_col and names_underlying(opt['base'],
                                                  _sym_col):
            # The Symbol column names the UNDERLYING's listed ticker:
            # this is the stock leg of an assignment/exercise whose
            # description quotes the contract ("ABC CORP ASSIGNMENT
            # OF OPTION CALL ABC 05/16/25 50"). Taking the option
            # identity from the text booked -100 contracts at $0
            # and dropped the sale (audit S062-19).
            opt = None
        settle_dt = self._date(row, 'Settlement Date', lineno,
                               required=False)
        # A BLANK settlement cell falls back to the standard cycle,
        # computed once the symbol (its listing) is known below.
        date_settle = (settle_dt.strftime("%Y-%m-%d") if settle_dt
                       else None)

        qty = self._num(row, 'Quantity', lineno)
        # The row's OWN money decides whether it is a zero-cash
        # option leg (audit R1-63). A word in the description used
        # to zero price, cash and commission on ANY row: an ASN
        # stock leg (100 @ strike, Net -5000) was booked at $0 cost,
        # a Buy/Sell of "ACME EXERCISE EQUIPMENT" vanished, and a
        # "... RIGHTS - EXPIRED" sale lost its proceeds. Only a row
        # with no cash is an expiry / assignment option leg; a row
        # WITH cash keeps it (an ASN/EX stock leg stays the marked
        # ASSIGN leg, which consumes the staged premium).
        _where = self._where(lineno)
        carries_cash = any(
            abs(parse_strict_number(row.get(c), field=c, where=_where,
                                    allow_blank=True, blank=0.0))
            > 0.005 for c in ('Gross Amount', 'Net Amount'))
        if carries_cash:
            if code_expired:
                raise BrokerageParseError(
                    f"{_where}: an EXP (expiry) row carries cash "
                    f"(Gross {row.get('Gross Amount')!r}, Net "
                    f"{row.get('Net Amount')!r}; {desc[:50]!r}) — an "
                    f"expiry has none; refusing to guess whether it "
                    f"is a sale.")
            if code_assigned and opt:
                raise BrokerageParseError(
                    f"{_where}: an {action_raw} option leg carries "
                    f"cash ({desc[:50]!r}) — a cash-settled exercise "
                    f"is not a shape this parser books; refusing to "
                    f"guess.")
            is_expired = False
            is_assigned = code_assigned       # the marked stock leg
            if is_assigned:
                # Direction from the cash: shares bought (Net < 0)
                # or delivered (Net > 0) on the assignment.
                _net = parse_strict_number(
                    row.get('Net Amount'), field='Net Amount',
                    where=_where)
                qty = abs(qty) if _net < 0 else -abs(qty)
        else:
            # A zero-cash row: an option's expiry/assignment leg, or
            # an expiring right (EXP / "- EXPIRED") at $0.
            is_assigned = code_assigned or (word_assigned and bool(opt))
            if is_assigned and not opt:
                raise BrokerageParseError(
                    f"{_where}: an {action_raw} row for "
                    f"{(row.get('Symbol') or '').strip()!r} is not an "
                    f"option and carries no cash ({desc[:50]!r}) — "
                    f"booking the shares at $0 would misstate the "
                    f"ACB; refusing to guess.")
            if not (is_trade or is_expired or is_assigned):
                # An assignment or exercise word sent it here: it may still
                # move shares or a commission (TJ-5614).
                return self._not_booked(
                    r, "the description names an assignment or exercise, but "
                    "the row is no option leg and has no Gross or Net Amount",
                    f"action {action_raw or activity_type or '?'!s} "
                    f"(zero-cash, not an option leg)")
        if is_trade:
            if abs(qty) < QTY_ZERO:
                # A trade of no units, with cash or without, stopped `tjs
                # run` at the schema check, naming no row (TJ-4543).
                raise zero_units_refusal(_where, action_raw,
                                         row.get('Quantity'))
            if action_raw == 'Buy' and qty < 0:
                # Questrade signs a buy positive and a sale negative;
                # a Buy with a negative Quantity was flipped to a buy
                # silently (re-audit A2-1057). Refused, as the
                # generic importer does.
                raise BrokerageParseError(
                    f"{self._where(lineno)}: a Buy row with a NEGATIVE "
                    f"Quantity {qty:g} ({desc[:50]!r}) — the action "
                    f"says purchase, the quantity says sale; refusing "
                    f"to guess.")
            qty = self.signed_quantity(qty, action_is_sell=(action_raw == 'Sell'))
        return _QtShape(carries_cash=carries_cash, date=date, date_settle=date_settle,
                        is_assigned=is_assigned, is_expired=is_expired, opt=opt, qty=qty,
                        time=time)

    def _trade_money(self, r, sh) -> "_QtMoney":
        """The price, the net and the commission: none for an expiry or an
        assignment without cash; else read from the row, the option size
        fitted to the gross, the commission's sign from the cash against
        the gross (an FX-settled row compared at its rate) and the money
        checked; an FX-settled CAD row relisted in USD at the rate."""
        row, lineno, desc = r.cells, r.line, r.desc
        currency = r.currency
        carries_cash, is_assigned = sh.carries_cash, sh.is_assigned
        is_expired, opt, qty = sh.is_expired, sh.opt, sh.qty
        mult = float(self.OPTION_MULTIPLIER) if opt else 1.0
        # The export never states a contract's size: 100 is assumed
        # unless the row's Gross shows a mini (B10).
        size_basis = 'assumed' if opt else ''
        if (is_expired or is_assigned) and not carries_cash:
            price = 0.0
            net = 0.0
            comm = 0.0
        else:
            price = self._num(row, 'Price', lineno)
            gross_signed = self._num(row, 'Gross Amount', lineno)
            comm_signed = self._num(row, 'Commission', lineno)
            net_signed = self._num(row, 'Net Amount', lineno)
            gross = abs(gross_signed)
            if opt and abs(price) > 0:
                def _fits(m, _q=qty, _p=price, _g=gross):
                    exp = abs(_q) * abs(_p) * m
                    return money_close(_g, exp, abs_tol=0.02, rel_tol=0.002)
                mult, size_basis = self.option_row_multiplier(
                    (row.get('Symbol') or '').strip() or desc[:30],
                    _fits)
            # SIGNED commission. The old abs(Commission) made a
            # REBATE a charge (2x the rebate wrong). The cash truth
            # is Questrade's own Net Amount (a buy's negative, a
            # sell's positive): the commission is a charge when a
            # buy cost MORE than its gross / a sell brought in
            # LESS, a rebate otherwise — and its size must be the
            # Commission column's (checked in _check_trade_money).
            cash = -net_signed if qty > 0 else net_signed
            fx_settled = bool(_FX_SETTLED_RE.search(desc))
            _rate = 1.0
            if r.is_trade and not opt and not price and abs(gross) > 0.005:
                # Shares bought or sold at Price 0 with a Gross: booked at
                # price 0, the Gross unchecked (the check needs a price;
                # TJ-4543). An assignment's or exercise's stock leg at
                # Price 0 is booked at its cash, as before (review round 1).
                raise BrokerageParseError(
                    f"{self._where(lineno)}: {r.action_raw} {qty:g} "
                    f"{(row.get('Symbol') or '').strip()} at Price 0 with "
                    f"Gross Amount {M.shown(gross_signed, 2):,.2f} — a share "
                    f"trade at Price 0 carrying cash: the Price cell is cut "
                    f"or the columns are shifted; refusing to book it. Fill "
                    f"the Price from the statement (the row is then checked "
                    f"against its Gross), or delete the row and enter the "
                    f"trade as a .tt line.")
            if fx_settled:
                # Net is CAD, Gross USD: compare in USD.
                _fx = _FX_SETTLED_RE.search(desc)
                _rtxt = _fx.group(1) if _fx else '0'
                _rate = float(_rtxt)
                if _rate <= 0:
                    # Booked on the CAD listing at the USD price (TJ-4542).
                    raise BrokerageParseError(
                        f"{self._where(lineno)}: a {currency}-settled trade states "
                        f"EXCHANGE RATE {_rtxt} ({desc[:60]!r}) — no "
                        f"rate converts its {'USD ' if currency == 'CAD' else ''}price; "
                        f"refusing to book it. "
                        f"Correct the rate and the Net Amount from the trade "
                        f"confirmation.")
                cash_cmp = cash / _rate
            else:
                cash_cmp = cash
            diff = (cash_cmp - gross) if qty > 0 else (gross - cash_cmp)
            comm = (math.copysign(abs(comm_signed), diff)
                    if abs(comm_signed) > 0 else 0.0)
            net = (gross + comm) if qty > 0 else (gross - comm)
            self._check_trade_money(lineno, desc, qty, price,
                                    gross_signed, comm_signed,
                                    diff, mult, fx_settled,
                                    cash=cash, rate=_rate, cur=currency)
            if fx_settled and currency != 'CAD' and _rate != 1:
                self._check_priced_in_cad(r, _rate, opt)

        # CAD-settled US trade (see _FX_SETTLED_RE): the security is
        # the US listing, and the ACB is the CAD the account paid —
        # Net Amount — not the USD gross read as if it were CAD
        # (which under-stated a Broadcom buy by the whole exchange
        # rate and filed it as SAMPMF.TO, a CDR-shaped symbol the
        # DISTINCT rule then kept apart from the real pool).
        # A CAD-priced trade settled in US dollars is the mirror: the cash is
        # the Net Amount, in USD, at the rate (`_check_priced_in_cad`).
        listing_currency = currency
        fx_m = _FX_SETTLED_RE.search(desc) if carries_cash else None
        if fx_m and float(fx_m.group(1)) > 0:
            rate = float(fx_m.group(1))
            if currency == 'CAD':
                listing_currency = 'USD'
            price = M.units(price * rate, 8)
            # SIGNED, like the non-FX branch (audit S014-06): a buy's
            # cost is -Net, a sale's proceeds +Net — abs() turned a
            # sale whose commission exceeded its gross (Net < 0)
            # into positive proceeds.
            if abs(net_signed) > 0:
                net = -net_signed if qty > 0 else net_signed
            else:
                net = M.units(net * rate, 8)
            # The commission in CAD too (re-audit A2-0615): it stayed
            # the USD-sized figure on a row whose price, gross and
            # net are CAD, so gross + commission != net and the fees
            # report / Schedule 3 outlays were short by the rate.
            # The CAD truth is the cash: the gap between Net and the
            # CAD gross.
            if comm:
                _gross_cad = abs(qty) * price * mult
                comm = M.units((net - _gross_cad) if qty > 0
                               else (_gross_cad - net), 2)
        return _QtMoney(comm=comm, listing_currency=listing_currency, mult=mult, net=net, price=price, size_basis=size_basis)

    def _check_priced_in_cad(self, r, rate: float, opt) -> None:
        """Refuse a trade settled in another currency than CAD whose
        EXCHANGE RATE (not 1) does not say what its price is in. The one
        shape read is the mirror of a CAD-settled US trade (`_FX_SETTLED_RE`):
        shares of a Canadian listing priced in CAD, paid in USD at the US
        dollars a Canadian one buys, under 1. Its gross was booked as US
        dollars (505.00 USD for 353.50 paid: backlog TJ-6471). No export
        seen holds a row of this side, so any other is not guessed at."""
        from taxjson.lib.markets import usd_unit_listing
        sym = canonical_ca_listing((r.cells.get('Symbol') or '').strip().upper(), r.currency)
        if (r.currency == 'USD' and rate < 1 and not opt
                and sym and usd_unit_listing(sym) != sym):
            return
        raise BrokerageParseError(
            f"{self._where(r.line)}: {r.action_raw} {(r.cells.get('Symbol') or '').strip()} "
            f"settled in {r.currency} states EXCHANGE RATE {rate:g} ({r.desc[:60]!r}): "
            f"the row does not say which currency its Price and Gross Amount are "
            f"in, or which listing was traded; refusing to guess. Take both from "
            f"the trade confirmation: delete the row and enter the trade as a "
            f".tt line.")

    def _trade_listing(self, r, opt, listing_currency: str) -> Tuple[str, str]:
        """(the listing a trade row is booked on, its listing currency): an
        option's OCC form, else the Symbol cell, upper-cased, an internal
        code resolved, under the listing currency's suffix
        (`_build_trade`; the refund plan's key, `_planned_trade`)."""
        row, lineno = r.cells, r.line
        if opt:
            symbol = self.format_occ_symbol(
                opt['right'], opt['base'], opt['expiry'], opt['strike'],
                where=self._where(lineno))
        else:
            # Upper-cased: 'sample.to' split the pool from SAMPLE.TO
            # (audit R1-71).
            symbol = (row.get('Symbol') or '').strip().upper()
            if symbol.startswith('.') and set(
                    symbol.strip('.').split('.')) <= known_suffixes() | {'U'}:
                # '.TO' was booked as a symbol of its own (TJ-4543).
                raise BrokerageParseError(
                    f"{self._where(lineno)}: {r.action_raw} row's Symbol "
                    f"{symbol!r} is a listing suffix with no ticker "
                    f"(missing required field 'symbol') — refusing to book "
                    f"it. Fill in the security's symbol from the statement.")
            # An internal code the run resolved from the project's
            # other exports (a later sale of transferred-in shares).
            # Or one a BRW journal leg of the account names (the
            # USD class of a security journaled from its CAD line).
            _inf = (self._journal_code(symbol.lstrip('.'))
                    or self._inferred_code(symbol.lstrip('.'))
                    if _INTERNAL_CODE_RE.match(symbol.lstrip('.'))
                    else None)
            if _inf is not None:
                symbol, listing_currency = _inf
        return self.apply_currency_suffix(symbol, listing_currency), listing_currency

    def _trade_dates(self, r, sh, symbol: str, listing_currency: str
                     ) -> Tuple[str, str, str]:
        """(date, clock, settlement day) `_build_trade` books a trade row at
        (`sh` its shape, `symbol` and `listing_currency` its listing): the
        export's own settle, else the cycle of the listing's market (an
        option's T+1); an expiry on the contract's own day, settled that
        day. The plans key a row's copies by the same days (`_planned_copy`):
        a copy whose Settlement Date is blank is the copy of one that states
        its cycle (backlog TJ-5998)."""
        date, time, date_settle = sh.date, sh.time, sh.date_settle
        opt, is_assigned, is_expired = sh.opt, sh.is_assigned, sh.is_expired
        if date_settle is None:
            # The LISTING's market decides the cycle and calendar,
            # not the row currency (A2-1052 / A2-1054): SAMPLF.U.TO in
            # USD settles through CDS (on the days both Canada and
            # the US settle, TJ-0705), a CAD-settled US stock on the
            # US calendar (lib/dates.settlement_calendar, the rule
            # every parser shares).
            from taxjson.lib.dates import settlement_calendar
            _mkt = settlement_calendar(symbol, listing_currency)
            if opt and not (r.code_assigned or r.word_assigned):
                # Options settle T+1 in every era; the equity
                # fallback (T+2 before the 2024 cutover) moved a
                # Dec-28 option sale into the next tax year (audit
                # R1-194). An exercise/assignment leg keeps its stock
                # leg's cycle — the two rows are one event.
                date_settle = self.settlement_date_t1(
                    date, "%Y-%m-%d", currency=_mkt)
            else:
                # Era- and market-aware fallback for a BLANK
                # settlement cell only (T+2 pre-cutover equities); a
                # present but unparseable cell is an error above.
                date_settle = self.equity_settlement_date(
                    date, _mkt, "%Y-%m-%d")

        if is_expired and not is_assigned:
            # An expiry has no settlement cycle, and Questrade posts
            # it the NEXT business day (a Friday expiry arrives
            # dated Monday): book it on the contract's own expiry
            # date, settle == date. The blank-settle fallback above
            # also added T+1 on top — a Dec-31 expiry crossed into
            # the next tax year either way.
            if opt:
                date = option_expiry_booking_date(
                    date, opt['expiry'])
                time = '16:00:00'
            else:
                # A right / warrant: its expiry date from the
                # description too (audit S065-04).
                date = non_option_expiry_booking_date(date, r.desc)
            date_settle = date
        return date, time, date_settle

    @builds("trade", "expiry", "assign")
    def _build_trade(self, r) -> "List[Dict[str, Any]] | Outcome":
        """A Buy / Sell, an expiry or an assignment (the flags classify set):
        its shape (`_trade_shape`; the skip it may find), the row it books
        (`_trade_tx`), the dates checked, the row (an expiry kept for the
        template's clamp)."""
        sh = self._trade_shape(r)
        if isinstance(sh, Outcome):
            return sh
        _tx = self._trade_tx(r, sh)
        self.check_settle_order(_tx['date'], _tx['date_settle'],
                                where=self._where(r.line),
                                what=repr(r.desc[:50]))
        if not sh.opt and not sh.is_expired and not sh.is_assigned:
            self.warn_zero_cost_buy(self._where(r.line), _tx['symbol'], sh.qty,
                                    _tx['price'], _tx['net_amount'])
        if sh.is_expired and not sh.is_assigned:
            self._expiries.append(_tx)
        return [_tx]

    def _trade_tx(self, r, sh) -> Dict[str, Any]:
        """The row `_build_trade` books from a trade row of shape `sh`, with
        none of the parse's state: its money (`_trade_money`), then the
        symbol (an option's OCC form, an internal code resolved), the settle
        the market gives when the export does not, an expiry dated its
        booking day (`_trade_dates`). The plans key a row's copies by its id
        (`_planned_copy`)."""
        m = self._trade_money(r, sh)
        opt, qty = sh.opt, sh.qty
        price, mult = m.price, m.mult
        symbol, listing_currency = self._trade_listing(r, opt, m.listing_currency)
        date, time, date_settle = self._trade_dates(r, sh, symbol, listing_currency)
        _tx = {
            'action': 'ASSIGN' if sh.is_assigned else 'BUYSELL',
            'date': date,
            'time': time,
            'date_settle': date_settle,
            'symbol': symbol,
            'quantity': qty,
            'currency': r.currency,
            'price': price,
            'commission': m.comm,
            'net_amount': m.net,
            # ×100 contract multiplier for options (mirrors RBC /
            # Webull's theoretical_gross): qty*price alone carried a
            # notional 100× too small into fee bucketing and per-row
            # reports.
            'gross_amount': self.theoretical_gross(
                qty, price, is_option=bool(opt), multiplier=mult),
            # Declared contract size: the schema notional check is
            # an error, not a guess, for rows that carry it. Its
            # basis says whether the export showed it (a mini's
            # Gross) or 100 was assumed (the engine notes that).
            'multiplier': mult,
            'account': self.DEFAULT_ACCOUNT,
            # Carry the raw description so a description-keyed
            # --security-overrides rule can correct a mislabeled ticker —
            # IB/RBC/Webull trade rows already do; Questrade's was the gap.
            'description': r.desc,
        }
        if m.size_basis:
            _tx['contract_size_basis'] = m.size_basis
        return _tx

    def _say_exchange_legs(self) -> None:
        """The file's `MGR` rows the parse books nothing for (TJ-6644)."""
        st = self._qt
        for legs, what in (
                (st.mgr_legs, "of a share exchange: taxjson-corp-actions books it (`tjs "
                              "run` does this); check the position if you parse without it"),
                (st.mgr_undone, "of an exchange that a later row takes back: read as an "
                                "entry and its reversal, nothing booked")):
            if legs:
                emit_line(f"note: {st.shown}: {len(legs)} MGR row(s) "
                          f"({', '.join(legs[:8])}{', ...' if len(legs) > 8 else ''}) {what}.")

    def finish(self, transactions: List[Dict[str, Any]], path: Path
               ) -> List[Dict[str, Any]]:
        """After the loop: the reversals paired with their originals, the
        stock-dividend notes of the rows kept, the corp-actions legs, the
        net-of-tax dividends and the $0 transfer-ins noted, the journal
        pairs noted (their costing follows the template's marks:
        `after_marks`); the file's cash events (`cash_events`, or why not,
        `cash_problem`: `_cash_events_of_rows`)."""
        st = self._qt
        rev_originals, reversals, sd_notes = st.rev_originals, st.reversals, st.sd_notes
        ca_legs, net_of_tax, no_book_value = st.ca_legs, st.net_of_tax, st.no_book_value
        journals, shown = st.journals, st.shown
        self._pair_reversals(transactions, rev_originals, reversals)
        _credits_before_reinvestments(transactions, st.reinvestments)
        _kept = {id(t) for t in transactions}
        for _tx, _msg in sd_notes:
            if id(_tx) in _kept:
                emit_line(_msg)
        if ca_legs:
            emit_line(f"note: {shown}: {len(ca_legs)} quantity-bearing DIS "
                  f"corporate-action leg(s) ({', '.join(ca_legs[:8])}"
                  f"{', ...' if len(ca_legs) > 8 else ''}) are not "
                  f"booked by the parser — taxjson-corp-actions books "
                  f"spinoff/rights chains (`tjs run` does this); "
                  f"check the position if you parse without it.")
        self._say_exchange_legs()
        taxable = self._is_taxable()
        if net_of_tax and taxable is not False:
            # ATTENTION (re-audit A2-0276 / A2-0282): income and the
            # foreign tax credit are wrong until the slip is used.
            emit_line(f"warning: ATTENTION: {shown}: {len(net_of_tax)} "
                  f"dividend(s) "
                  f"marked NON-RES TAX WITHHELD are booked at the NET "
                  f"amount — the export gives neither the gross nor the "
                  f"tax ({'; '.join(net_of_tax[:6])}"
                  f"{'; ...' if len(net_of_tax) > 6 else ''}). In a "
                  f"TAXABLE account the income is understated and the "
                  f"foreign tax credit missing: take the gross and the "
                  f"withholding from "
                  f"{self.law('the T5/NR4 slip', 'the year-end tax statement (Form 1099-DIV / 1042-S, or the NR4 a Canadian payer issues)', 'the year-end tax slip')}"
                  f"."
                  f"{'' if taxable else ' (Account type unknown — ignore in a registered account.)'}")
        debits = self._debits_undoing_nothing(st)
        if debits and taxable is not False:
            self._say_tax_debits(st.shown, debits, taxable)
        if (no_book_value and taxable is not False
                and not self.transfer_costs_checked_downstream):
            # What actually happens (audit S063-00): a TAXABLE account's
            # TRANSFER rows are custody evidence kept OUT of the books,
            # so the shares never enter the pool and their later sale
            # reads short — no gain at all. The remedy the pipeline
            # accepts is the real acquisition as a backdated .tt BUYSELL
            # (or a .tt OPENING cost=unknown line); a .tt TRANSFER is refused in a taxable
            # account and there is no OPENING_BALANCE .tt action.
            # ATTENTION (re-audit A2-0276 / A2-0283): the sale reads
            # as a short and the year's gain is missing.
            emit_line(f"warning: ATTENTION: {shown}: {len(no_book_value)} "
                  f"transfer-in(s) carry no TRANSFER BOOK VALUE "
                  f"({'; '.join(no_book_value[:6])}"
                  f"{'; ...' if len(no_book_value) > 6 else ''}). In a "
                  f"TAXABLE account transfers are kept out of the books, "
                  f"so these shares have no cost and their sale will "
                  f"read as a short: book the real acquisition (date, "
                  f"quantity, the sending broker's "
                  f"{self.law('ACB', 'cost basis', 'cost')}) as a .tt BUYSELL "
                  f"row, or open it at an unknown cost with a .tt OPENING "
                  f"cost=unknown line (`tjs find-missing-history "
                  f"--write-missing-history`)."
                  f"{'' if taxable else ' (Account type unknown — ignore in a registered account.)'}")
        if journals:
            emit_line(f"note: {shown}: {len(journals)} BRW journal row(s) "
                  f"move units between the CAD and USD lines of one "
                  f"security ({', '.join(journals[:6])}) — booked as "
                  f"TRANSFER legs; in a Canadian project `tjs run` "
                  f"joins a paired journal's two lines as one security, "
                  f"as a ticker.map TOBASE line (e.g. TOBASE "
                  f"SAMPLF.U.TO SAMPLF.TO) would, so the pair nets out.")
        self._cash_events_from(self._cash_events_of_rows)
        return transactions

    def _cash_events_of_rows(self) -> List[Dict[str, Any]]:
        """The file's cash events for the FX-on-cash ledger v2
        (lib/cash_events, tax-logic CA-FX-07), from the cash rows classify
        noted (`note_cash`): each FX conversion (FXT — Questrade prints its
        two legs as two rows of one account and day, the currency left
        negative and the one received positive) as one FXCONV; each
        deposit, withdrawal or contribution (CON, DEP, EFT, EWD, WDR, CTR)
        and each cash-only transfer journal (TF6 with no units) as a
        CASHMOVE; stock-lending income (LFJ, which the books do not carry)
        and a commission refund no trade took (`_qt_refund_amount`, left
        UNBOOKED) as a FLOW; one netted into its trade as an event that
        moves none (lib/cash_lines `refund`). A conversion leg with no other leg that day is a
        CASHMOVE the user declares. The export carries no cash balance: a
        CASHBAL .tt line gives the ledger one.

        The rows were noted in the order they happened (`_qt_real_order`:
        a newest-first export bottom-up), and the events keep that order —
        v2 replays one day's events in intake order. The two legs of one
        conversion are adjacent: a leg pairs with the account's previous
        conversion leg that day when that one moved the other way in
        another currency. Read in file order, a newest-first export
        replayed two same-day conversions backward and paired a leg with
        the wrong conversion (audit finding 75). A cash row whose Quantity
        or Net Amount cannot be read (`_cash_amounts`), or whose
        Transaction Date is not a date (`_cash_day`), raises
        BrokerageParseError naming the line: the file's `cash_problem`
        (`_cash_events_from`; the ledger computes nothing), never a refused
        parse. Once lib/cash_readers/questrade.py read the export a second
        time (PLAN step 16 commit 9)."""
        from taxjson.lib.privacy import hash_broker_account
        from taxjson.lib import cash_lines as CL
        name = self._qt.shown
        # One slot per event, in real order; a conversion takes the slot of
        # its first leg and fills it when its second leg arrives.
        out: List[Optional[Dict[str, Any]]] = []
        # (account, day, settle) -> (slot, leg) of the leg awaiting its pair
        pending: Dict[Tuple[str, str, str], Tuple[int, Dict[str, Any]]] = {}

        def _lone(key, slot, leg):
            acct, d, s = key
            ev = CL.move(d, leg["cur"], leg["net"], settle=s, where=name,
                         account=acct,
                         desc="FXT conversion leg with no other leg")
            ev['line_where'] = leg["where"]
            out[slot] = ev

        def _fx_leg(key, leg):
            prev = pending.pop(key, None)
            if prev is not None:
                slot, first = prev
                if (first["cur"] != leg["cur"]
                        and (first["net"] < 0) != (leg["net"] < 0)):
                    o, i = (first, leg) if first["net"] < 0 else (leg, first)
                    acct, d, s = key
                    ev = CL.conv(d, o["cur"], -o["net"], i["cur"], i["net"],
                                 settle=s, where=name, account=acct,
                                 desc="FXT")
                    ev['line_where'] = o["where"]
                    out[slot] = ev
                    return
                _lone(key, slot, first)
            out.append(None)
            pending[key] = (len(out) - 1, leg)

        for r in self._cash_rows:
            row, lineno = r.cells, r.line
            action, atype = r.action_raw, r.activity_type
            qty, net = self._cash_amounts(r)
            cur = (row.get('Currency') or '').strip().upper()
            if not cur or abs(net) < 0.005:
                continue
            is_fx = action == 'FXT' or atype == 'FX conversion'
            is_move = (abs(qty) < 1e-9 and not (row.get('Symbol') or '').strip()
                       and (atype in _QT_CASH_MOVE_TYPES
                            or action in _QT_CASH_MOVE_CODES))
            is_tf = (abs(qty) < 1e-9 and (action == 'TF6'
                                          or atype == 'Transfers'))
            is_lfj = action == 'LFJ'
            # A commission refund (TJ-5689) is never a deposit to declare:
            # one no trade took is a FLOW, cash received at the day's rate;
            # one booked against its trade moves none of its own (the
            # trade's row carries it); each marked (cash_lines `refund`).
            is_refund = _qt_refund_amount(row) is not None
            if not (is_fx or is_move or is_tf or is_lfj or is_refund):
                continue
            d = self._cash_day(row, 'Transaction Date', lineno)
            s = self._cash_day(row, 'Settlement Date', lineno) or d
            raw_acct = (row.get('Account #') or '').strip()
            acct = hash_broker_account(raw_acct) if raw_acct else ''
            where = f"{name}:{lineno}"
            if is_fx:
                _fx_leg((acct, d, s), {"cur": cur, "net": net, "where": where})
                continue
            if is_lfj:
                ev = CL.flow(d, cur, net, settle=s, where=name, account=acct,
                             desc="LFJ stock-lending income")
            elif is_refund:
                ev = CL.refund(
                    d, cur, net, settle=s, where=name, account=acct,
                    booked=(self._qt.key, lineno) in self._ctx.refund_trade,
                    desc=f"{action} commission refund",
                    row=self.asked_key(self._qt.path, lineno, row))
            else:
                ev = CL.move(d, cur, net, settle=s, where=name, account=acct,
                             desc=action or atype)
            ev['line_where'] = where
            out.append(ev)
        for key, (slot, leg) in list(pending.items()):
            _lone(key, slot, leg)
        return [ev for ev in out if ev is not None]

    def _cash_amounts(self, r) -> Tuple[float, float]:
        """A noted cash row's Quantity and Net Amount, a blank 0. One that
        cannot be read is refused BY NAME: the parse counts a deposit,
        withdrawal, conversion or cash-only journal as a non-event without
        reading its Net Amount, so nothing else named it, and the row
        vanished from a ledger that then computed (2026-10 audit C01). The
        refusal is the file's `cash_problem`, never a refused parse."""
        row, lineno, name = r.cells, r.line, self._qt.shown
        try:
            qty = parse_strict_number(row.get('Quantity'), field='Quantity',
                                      where=f"{name} line {lineno}",
                                      allow_blank=True, blank=0.0)
            net = parse_strict_number(row.get('Net Amount'),
                                      field='Net Amount',
                                      where=f"{name} line {lineno}",
                                      allow_blank=True, blank=0.0)
        except (ValueError, BrokerageParseError) as e:
            msg = str(e)
            if not msg.startswith(name):
                msg = f"{name} line {lineno}: {msg}"
            raise BrokerageParseError(
                f"{msg} — a {r.action_raw or r.activity_type} cash row the "
                f"FX-on-cash ledger reads; fix the cell in the export") from None
        return qty, net

    def _cash_day(self, row: Dict[str, Any], col: str, lineno: int) -> Optional[str]:
        """A cash row's day (YYYY-MM-DD) from `col`: None for a blank or
        unreadable Settlement Date (the event settles on its trade day); a
        Transaction Date that is not one raises BrokerageParseError (the
        file's `cash_problem`: the parse never reads a conversion's or a
        deposit's dates)."""
        raw = (row.get(col) or '').strip()
        dt = self.parse_date(raw, *_DATE_FMTS) if raw else None
        if dt is None and col == 'Transaction Date':
            raise BrokerageParseError(f"{self._qt.shown} line {lineno}: {col} "
                                      f"{raw!r} is not a date")
        return dt.strftime('%Y-%m-%d') if dt else None

    def after_marks(self, transactions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """The journal pairs costed from their book values: after the
        template's split-fill marks, as the one loop had it, so the marks
        see the legs as the loop made them and the ids stay as they were
        (TJ-2246)."""
        self._cost_journal_pairs(self._qt.journal_txs)
        return transactions

    def release(self) -> None:
        self._qt = None                 # the export's pairings and notes released

    def statement_accounts(self) -> set:
        """The `Account #` values of the last parsed export (audit
        A2-0008: Questrade exports name their account, so statements of
        two broker accounts are told apart like IB's)."""
        return set(getattr(self, '_qt_accounts', set()))

    @staticmethod
    def _cost_journal_pairs(legs: List[Dict[str, Any]]) -> None:
        """Carry the journaled units' cost on both BRW legs: the IN leg
        states the book value in its own currency ("BOOK VALUE: $2468.13
        CNV@ 1.3579"), the OUT leg is the same cost at the stated rate.
        Where the pair does not net (no JOURNAL rule, or a sheltered
        custody view that rewrites TRANSFER to BUYSELL at its net), the
        cost moves with the units instead of a $0-cost lot."""
        rates = {id(t): t.pop('_cnv', None) for t in legs}
        for i in legs:
            if i['quantity'] <= 0 or not i.get('book_value'):
                continue
            bv = float(i['book_value'])
            i['net_amount'] = i['gross_amount'] = bv
            i['price'] = M.units(bv / i['quantity'], 8)
            # The SAME security's other line only (re-audit A2-1061: two
            # journals on one date swapped their costs): SAMPLF.U.TO and
            # SAMPLF.TO share the root SAMPLF.
            # A paired currency journal's legs carry its id
            # (_plan_qt_journals).
            out = next((o for o in legs if o['quantity'] < 0
                        and o['date'] == i['date']
                        and (o.get('journal_pair') == i['journal_pair']
                             if i.get('journal_pair') else
                             _journal_root(o['symbol'])
                             == _journal_root(i['symbol']))
                        and abs(o['quantity'] + i['quantity']) < 1e-9
                        and not o.get('net_amount')), None)
            if out is None:
                continue
            rate = rates.get(id(i))
            o_bv = (M.units(bv * rate, 2)
                    if rate and out['currency'] != i['currency'] else bv)
            out['net_amount'] = out['gross_amount'] = o_bv
            out['price'] = M.units(o_bv / abs(out['quantity']), 8)

    def _check_trade_money(self, lineno, desc, qty, price, gross, comm,
                           diff, mult, fx_settled, *, cash=None,
                           rate=1.0, cur='CAD') -> None:
        """Per-row money check that FAILS CLOSED: |Net Amount| must
        differ from |Gross Amount| by exactly |Commission| (`diff`), and
        |Gross| must be |qty| x Price x multiplier (100 per option). A
        header-only column swap or a mislabelled column used to book
        silently; a CAD-settled US trade (EXCHANGE RATE in the
        description) nets in CAD and is exempt from the first
        identity."""
        where = self._where(lineno)
        if abs(price) > 0:
            expected = abs(qty) * abs(price) * mult
            if not money_close(gross, expected, abs_tol=0.02, rel_tol=0.002):
                raise BrokerageParseError(
                    f"{where}: |Gross Amount| {M.shown(abs(gross), 2):,.2f} is not "
                    f"|Quantity| {abs(qty):g} x Price {price:g} x "
                    f"{mult:g} = {M.shown(expected, 2):,.2f} ({desc[:50]!r}) — a "
                    f"swapped or mislabelled column; refusing to book "
                    f"it.")
        if not fx_settled and abs(abs(diff) - abs(comm)) > 0.011:
            raise BrokerageParseError(
                f"{where}: Net Amount differs from Gross Amount "
                f"{M.shown(gross, 2):,.2f} by {M.shown(abs(diff), 2):,.2f}, not by the "
                f"Commission {M.shown(abs(comm), 2):,.2f} ({desc[:50]!r}) — a "
                f"swapped or mislabelled column; refusing to book it.")
        if fx_settled and cash is not None:
            # CAD-settled US trade (audit R1-73): the CAD cash (a buy's
            # cost, a sale's proceeds) must be the USD Gross at the
            # stated rate, give or take the Commission (Questrade's
            # column may carry it in either currency). The exemption
            # above let a wrong or column-swapped CAD Net book; so did
            # a Net of 0, booked at Gross x rate (TJ-4542).
            expected = abs(gross) * rate
            resid = abs(cash - expected)
            tol = 0.011 + 1e-5 * abs(cash)
            if not any(abs(resid - c) <= tol
                       for c in (abs(comm), abs(comm) * rate)):
                raise BrokerageParseError(
                    f"{where}: {cur} Net Amount {M.shown(abs(cash), 2):,.2f} is not the "
                    f"{'USD ' if cur == 'CAD' else ''}Gross {M.shown(abs(gross), 2):,.2f} x EXCHANGE RATE {rate:g} = "
                    f"{M.shown(expected, 2):,.2f} give or take the Commission "
                    f"{M.shown(abs(comm), 2):,.2f} ({desc[:50]!r}) — a wrong or "
                    f"swapped column; refusing to book it. Correct the Net "
                    f"Amount and the rate from the trade confirmation.")

    def _parse_cash_in_lieu(self, row, currency, desc, lineno,
                            rev_originals, reversals):
        """CIL -> a same-day pair (the fraction acquired at $0, sold for
        the cash), both at the row's own clock (`_row_clock`): the sale is
        the generated leg and has no clock of its own, so it takes its
        parent's and is emitted right after it; rows at one moment keep
        the emitted order (CA-DATE-14 / US-DATE-13), so nothing of the
        day comes between the two. SIGNED (audit R1-66): Net Amount > 0
        is the cash in lieu; Net Amount < 0 is Questrade REVERSING an
        earlier CIL, which cancels that original (paired in
        _pair_reversals) — abs() booked it as a second sale, the cash
        counted twice as gain."""
        m = _CIL_RE.search(desc)
        frac = (desc_number(m.group(1), where=self._where(lineno),
                            field='CASH IN LIEU fraction') if m else 0.0)
        net = self._num(row, 'Net Amount', lineno)
        cash = abs(net)
        if frac <= 0 or cash <= 0:
            return Outcome.skip("CIL row with no fraction/cash")
        sym_raw, scur = self._resolve_symbol(row, currency, lineno)
        sym = self.apply_currency_suffix(sym_raw, scur)
        key = ('CIL', sym, M.units(frac, 6), M.units(cash, 2))
        if net < 0:
            reversals.append((key, lineno, desc))
            return Outcome.consumed()     # read into parser state
        date, time = _row_clock(self._date(row, 'Transaction Date', lineno))
        base = {'date': date, 'time': time, 'date_settle': date, 'symbol': sym,
                'currency': currency, 'commission': 0.0,
                'account': self.DEFAULT_ACCOUNT, 'description': desc}
        legs = [
            {**base, 'action': 'BUYSELL',
             'quantity': frac, 'price': 0.0, 'net_amount': 0.0,
             'gross_amount': 0.0},
            {**base, 'action': 'BUYSELL',
             'quantity': -frac, 'price': M.units(cash / frac, 8),
             'net_amount': cash, 'gross_amount': cash},
        ]
        rev_originals.setdefault(key, []).append(legs)
        self._qt.orig_line[id(legs)] = lineno
        return legs

    @staticmethod
    def _debits_undoing_nothing(st) -> List[tuple]:
        """The NON-RES TAX WITHHELD debits but those that take back, to the
        cent, a net dividend the export booked with the same mark for the
        security, on that day or before: an ordinary reversal, one to a
        dividend. (No tax is all of its own dividend.)"""
        credits = list(st.net_credits)
        left = []
        for d in sorted(st.tax_debits, key=lambda d: d[1]):
            undone = [c for c in credits if c[0] == d[0] and c[3] == d[3] and c[1] <= d[1]
                      and M.shown(c[4] + d[4], 2) == 0]
            if undone:
                credits.remove(max(undone, key=lambda c: c[1]))
            else:
                left.append(d)
        return left

    @staticmethod
    def _say_tax_debits(shown: str, debits: List[tuple], taxable: Optional[bool]) -> None:
        """The NON-RES TAX WITHHELD rows that take money out, beside the
        net dividends' ATTENTION: booked as negative dividends, they were
        the one such row nothing named (TJ-6535). No fixture shows whether
        Questrade prints the tax as a row of its own, and a reversal looks
        the same, so the row is not read as a TAX row: what to check, and
        the line that books the tax if it is the tax (a ticker.map WITHHOLD
        line restates only a net grossed up at an assumed rate)."""
        n = len(debits)
        named = "; ".join(f"{sym} {day} {M.shown(net, 2):.2f}"
                          for sym, day, _t, _c, net in debits[:6])
        sym, day, time, cur, net = debits[0]
        emit_line(f"warning: ATTENTION: {shown}: {n} row(s) marked NON-RES TAX WITHHELD "
              f"take money out ({named}{'; ...' if n > 6 else ''}) and are booked as negative "
              f"dividends: the export does not say whether each is the tax withheld on a "
              f"dividend or the reversal of an earlier net dividend. Check the statement. A "
              f"reversal needs nothing. If it is the tax, in a TAXABLE account the income is "
              f"understated and the foreign tax credit missing: take the row out of every "
              f"export that holds it and write the tax in a .tt file (`TAX {day} {time} {sym} "
              f"0 {cur} 0 {M.shown(-net, 2):.2f}` for the first). A ticker.map WITHHOLD line "
              f"does not reach a Questrade row."
              f"{'' if taxable else ' (Account type unknown — ignore in a registered account.)'}")

    def _pair_reversals(self, transactions, rev_originals, reversals):
        """Each CIL/REI/stock-dividend reversal row cancels one original
        with the same symbol, quantity and amount: both drop out. The
        pairing is planned across ALL of the account's exports
        (_plan_qt_reversals): an original in last year's export is
        cancelled there, and every overlapping copy of it drops out. A
        reversal whose original is in no export of the account is
        REFUSED — booking it would either duplicate the event (the old
        abs()) or invent one."""
        key_f = self._qt.key
        paired = self._ctx.rev_paired.get(key_f, set())
        dropped = self._ctx.rev_drop.get(key_f, set())
        for key, lineno, desc in reversals:
            if lineno not in paired:
                kind, sym, qty, amt = key
                raise BrokerageParseError(
                    f"{self._where(lineno)}: a {kind} reversal "
                    f"({sym} {qty:g}, {M.shown(amt, 2):,.2f}; {desc[:50]!r}) whose "
                    f"original {kind} row (on or before it) is in no "
                    f"export of this account — refusing to book it as a "
                    f"second event. Add the export that holds the "
                    f"original, or book the correction in a .tt file.")
        drop = set()
        for groups in rev_originals.values():
            for grp in groups:
                if self._qt.orig_line.get(id(grp)) in dropped:
                    drop.update(id(leg) for leg in grp)
        if drop:
            transactions[:] = [t for t in transactions
                               if id(t) not in drop]

    def _parse_fee(self, row, currency, desc, lineno):
        """FCH / 'Fees and rebates' row → FEE. Questrade signs Net
        Amount as cash (a charge NEGATIVE, a rebate POSITIVE); the repo
        FEE convention is positive = charged, so the sign flips. Bound
        to the ticker the description names ("# SHARES TKR") so the
        fee report can group it; CASH when it names none. None on a
        zero amount (nothing to book)."""
        net = self._num(row, 'Net Amount', lineno)
        if abs(net) < 1e-9:
            return None
        dt = self._date(row, 'Transaction Date', lineno)
        date = dt.strftime('%Y-%m-%d')
        time = dt.strftime('%H:%M:%S')
        m = _FEE_SHARES_TICKER_RE.search(desc or '')
        # Upper case, as every other row's symbol this parser reads (a fee
        # row's alone kept the cell's: backlog TJ-4601, TJ-4605).
        sym_raw = (m.group(1) if m
                   else (row.get('Symbol') or '').strip().lstrip('.')).upper()
        symbol = self.apply_currency_suffix(sym_raw, currency) if sym_raw else 'CASH'
        return {
            'action': 'FEE',
            'date': date, 'time': time, 'date_settle': date,
            'symbol': symbol, 'quantity': 0.0, 'currency': currency,
            'net_amount': -net, 'type': 'fee',
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
        }

    def _parse_reinvestment(self, row, currency, desc, lineno,
                            rev_originals, reversals):
        """REI (DRIP) -> a BUYSELL buy. SIGNED (audit R1-66): shares in
        (Quantity > 0) paid for (Net Amount < 0) is the purchase; the
        negated row (Quantity < 0, Net > 0) is Questrade REVERSING it,
        which cancels the original (paired in _pair_reversals) — abs()
        booked it as a second buy, phantom shares in the pool."""
        qty_s = self._num(row, 'Quantity', lineno)
        net_s = self._num(row, 'Net Amount', lineno)
        qty, net = abs(qty_s), abs(net_s)
        if qty <= 1e-12 and net < 0.005:
            return Outcome.nonevent("REI row with no shares and no cash")
        if qty <= 1e-12 or net < 0.005:
            # Units with no cash (an in-kind reinvestment: is there a
            # separate cash DIV row? the export does not say) or cash
            # with no units. Skipping it lost the units and left a
            # phantom short at the next sale, under a note that said the
            # row had no shares (audit S063-06). RBC refuses the same.
            raise BrokerageParseError(
                f"{self._where(lineno)}: REI (reinvestment) row with "
                f"Quantity {qty_s:g} and Net Amount {M.shown(net_s, 2):,.2f} "
                f"({desc[:50]!r}) — a reinvestment buys units for cash; "
                f"with {'no cash' if qty > 1e-12 else 'no units'} the "
                f"parser cannot tell the purchase (and any income) apart. "
                f"Book it in a .tt file (the units at the REINV@ price) "
                f"and delete the row.")
        if (qty_s > 0) == (net_s > 0):
            raise BrokerageParseError(
                f"{self._where(lineno)}: REI row with Quantity {qty_s:g} "
                f"and Net Amount {M.shown(net_s, 2):,.2f} of the same sign "
                f"({desc[:50]!r}) — a reinvestment buys shares for cash "
                f"(or a reversal returns both); refusing to guess.")
        sym_raw, scur = self._resolve_symbol(row, currency, lineno,
                                             rei=True)
        key = ('REI', self.apply_currency_suffix(sym_raw, scur),
               M.units(qty, 6), M.units(net, 2))
        if qty_s < 0:
            reversals.append((key, lineno, desc))
            return Outcome.consumed()     # read into parser state
        date, time = _row_clock(self._date(row, 'Transaction Date', lineno))
        sdt = self._date(row, 'Settlement Date', lineno, required=False)
        date_settle = sdt.strftime('%Y-%m-%d') if sdt else date
        self.check_settle_order(date, date_settle, where=self._where(lineno),
                                what=repr(desc[:50]))
        m = REINV_PRICE_RE.search(desc)
        # 'REINV@C$1,234.56' is 1234.56, not 1 (audit S062-20); a  # pii-ok
        # decimal comma falls back to the cash / units.
        price = desc_number(m.group(1), strict=False) if m else None
        mc = REINV_CUR_RE.search(desc)
        price_cur = (REINV_CUR.get(mc.group(1).upper(), '?') if mc
                     else currency)
        bad = reinvest_identity_error(qty, net, price, price_cur, currency)
        if bad:
            raise BrokerageParseError(
                f"{self._where(lineno)}: REI row: {bad} ({desc[:50]!r}) "
                f"— a wrong or shifted column; refusing to book it as the "
                f"units' cost (re-audit A2-0268).")
        # A REINV@C$ price on a USD row (U$ on a CAD row) is another
        # currency's number: booked at the cash per unit instead.
        price = reinvest_row_price(qty, net, price, price_cur, currency)
        if not price:
            price = M.units(net / qty, 8)
        tx = {
            'action': 'BUYSELL',
            'date': date, 'time': time, 'date_settle': date_settle,
            'symbol': key[1],
            'quantity': qty, 'currency': currency,
            'price': price, 'net_amount': net, 'gross_amount': net,
            'commission': 0.0,
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
        }
        if scur and scur != currency:
            # The listing's currency is not the cash's (a TSX listing's
            # DRIP paid on the USD side, _rei_listing): the native books
            # restate the row in the listing's currency.
            tx['listing_currency'] = scur
        _grp = [tx]
        rev_originals.setdefault(key, []).append(_grp)
        self._qt.orig_line[id(_grp)] = lineno
        return tx

    @staticmethod
    def _is_stock_split(action_raw, activity_type, desc):
        """A forward stock split distribution. Questrade books it as a DIS /
        'Dividends' row with 'STK SPLIT'/'STOCK SPLIT' in the description. The
        marker is specific enough not to match a normal trade whose name
        mentions a due-bill split."""
        return _qt_split_words(desc) and (
            action_raw == 'DIS' or activity_type == 'Dividends')

    @staticmethod
    def _is_cash_only(row) -> bool:
        """Cash and no shares: a dividend, whatever its description
        says ('... POST STOCK SPLIT' dropped the income into the split
        branch — audit S063-07). Unparseable cells: not cash-only (the
        branch that reads them names the row)."""
        try:
            qty = parse_strict_number(row.get('Quantity'), allow_blank=True,
                                      blank=0.0)
            net = parse_strict_number(row.get('Net Amount'),
                                      allow_blank=True, blank=0.0)
        except BrokerageParseError:
            return False
        return abs(qty) < 1e-9 and abs(net) >= 0.005

    def _cell_kind(self, row, currency: str) -> str:
        """What a row's Symbol cell names (lib/listing_evidence CELL_*): a
        listing (SYQ.TO), a bare ticker, an internal or dotted dividend
        code, or nothing."""
        from taxjson.lib import listing_evidence as LP
        raw = (row.get('Symbol') or '').strip().upper()
        sym = raw.lstrip('.')
        if not sym:
            return LP.CELL_BLANK
        if _INTERNAL_CODE_RE.match(sym) or raw.startswith('.'):
            return LP.CELL_CODE
        return (LP.CELL_LISTING if canonical_ca_listing(sym, currency) is not None
                else LP.CELL_BARE)

    def _evidence(self, row, lineno, currency, at, *, n, q) -> str:
        """A split row's evidence (lib/listing_evidence `evidence_text`):
        what it states, for the merge's second reading of the lines of its
        security (tax-logic CA-XLIST-02; backlog TJ-5947). `at`: the
        listing the parse books it on, as before. It reads the parse and
        writes nothing of it: its key is `row_key`'s, never `unbooked_key`'s
        (which numbers the rows it is asked of, and would renumber an
        UNBOOKED row's key)."""
        from taxjson.lib import listing_evidence as LP
        from taxjson.lib.brokerages.base import row_key
        from taxjson.lib.cross_listings import listing_root
        kind = self._cell_kind(row, currency)
        sym = (row.get('Symbol') or '').strip().upper()
        name = _get_desc_key(row.get('Description') or '')
        own = (self.apply_currency_suffix(sym, currency)
               if kind in (LP.CELL_BARE, LP.CELL_LISTING) else '')
        lines = (self._ctx.lines_named(self, listing_root(at), name)
                 if self._ctx and name and at else {})
        names = self._ctx.line_names(self, listing_root(at)) if self._ctx and at else {}
        return LP.evidence_text(
            n=n, q=q, cell=kind,
            row=row_key(self._qt.path, lineno, row, 1, self.key_names.get(str(self._qt.path))),
            name=name, side=currency, own=own, at=at, lines=lines, names=names)

    def _parse_split(self, row, currency, desc, lineno):
        """Emit a SPLIT scaling the existing pool by (held + received)/held —
        a non-taxable share-count change, not a dividend. Questrade reports the
        NEW shares in Quantity, the held count as 'ON <held> SHS', and a temp
        internal Symbol (e.g. X000001); the real ticker is resolved from a
        trade of the same security, so the SPLIT lands on the pool the user
        actually holds. The row, or None for one not understood (warned), or
        the refusal's words (a str, said UNBOOKED by `_build_split`) when a
        spin-off chain the position plan cannot place could turn the holding's
        side (`chain_doubt`, TJ-5900), or when the exports' rows net a short
        of another size than the shares the split is on."""
        received = self._num(row, 'Quantity', lineno)
        m = _SPLIT_ON_SHS_RE.search(desc)
        # A decimal comma ('ON 1,5 SHS') is refused, never read as 15
        # (audit S062-13): the ratio rescales the whole pool.
        held = (desc_number(m.group(1), where=self._where(lineno),
                            field="split base 'ON N SHS'") if m else 0.0)
        if not m or received == 0 or held <= 0:
            emit_line(f"warning: Questrade stock-split row not understood "
                  f"(need 'ON N SHS' and a nonzero quantity), skipping: "
                  f"{desc!r}")
            return None
        symbol, scur = self._resolve_symbol(row, currency, lineno)
        raw_sym = (row.get('Symbol') or '').strip().lstrip('.').upper()
        if not symbol and not raw_sym:
            emit_line(f"warning: Questrade stock split: couldn't resolve a traded "
                  f"ticker for {symbol!r} ({desc!r}); the SPLIT may not apply "
                  f"to the right pool — add a ticker.map rule if needed.")
        symbol = self.apply_currency_suffix(symbol, scur)

        dt = self._date(row, 'Transaction Date', lineno)
        # On a SHORT position the split DEBITS shares (Quantity < 0 for
        # a forward split): (held + received)/held gave 0.95 for a
        # 21-for-20 and 0 for a 2-for-1 (audit S063-08). The account's
        # own trades say which side the pool is on; a long (or unknown)
        # pool keeps the signed rule (a negative quantity is then a
        # reverse split).
        # The broker account's own position (backlog TJ-0672), with
        # earlier splits replayed and overlapping copies counted once
        # (_plan_qt_positions).
        day, acct = dt.strftime("%Y-%m-%d"), (row.get('Account #') or '').strip()
        pos = self._ctx.position_on(symbol, day, before=True, account=acct) \
            if self._ctx else 0.0
        doubt = self._ctx.chain_doubt(symbol, day, acct, pos) if self._ctx else None
        why = None
        if doubt is not None:
            # A spin-off chain the plan cannot place could turn the side:
            # refused, never read on a guess (TJ-5900).
            why = (f"depends on a spin-off or rights chain of {doubt.date} "
                   f"({doubt.desc[:60]!r}) that the corporate-action stage "
                   f"books on a listing the parser cannot tell")
        elif pos < -1e-9 and abs(-pos - held) > 1e-6:
            # The exports' rows net short, by another size than the shares
            # the split is on: a holding they do not hold whole (bought in
            # a .tt line, folded by ticker.map) may be long. Refused, never
            # read on the exports' rows alone (the review of TJ-5900).
            why = (f"is not clear: the exports' rows before it net short "
                   f"{-pos:g}, not the {held:g} shares it is on (a purchase "
                   f"or sale in no export: an older export missing, a .tt "
                   f"line, a ticker.map rule)")
        if why is not None:
            sides = [f"{r:g} on a {side} holding" for r, side in (
                ((held + received) / held, 'long'), ((held - received) / held, 'short'))
                if r > 0]
            return (f"{(row.get('Action') or '').strip() or '?'} {symbol} stock "
                    f"split ({desc[:60]!r}): whether the holding before it is "
                    f"long or short {why} — NOT booked: SPLIT "
                    f"{' or '.join(sides) or 'no ratio'}.")
        if pos < -1e-9:
            ratio = (held - received) / held
        else:
            ratio = (held + received) / held
        if ratio <= 0:
            emit_line(f"warning: Questrade stock-split row gives a ratio of "
                  f"{ratio:g} for {symbol} ({desc!r}) — not booked.")
            return None
        return {
            'action': 'SPLIT',
            'date': dt.strftime("%Y-%m-%d"),
            'time': dt.strftime("%H:%M:%S"),
            'date_settle': dt.strftime("%Y-%m-%d"),
            'symbol': symbol,
            'symbol_new': '',
            'quantity': ratio,
            'currency': currency,
            'price': 0.0,
            'net_amount': 0.0,
            'account': self.DEFAULT_ACCOUNT,
            'description': desc,
            **self._split_evidence(row, lineno, currency, symbol, held, received),
        }

    def _split_evidence(self, row, lineno, currency, symbol, held, received
                        ) -> Dict[str, str]:
        """{"listing_evidence": the row's evidence} for the merge's second
        reading of the split (lib/questrade_split_readings; tax-logic CA-XLIST-02,
        backlog TJ-5947), only where `split_evidence` asks for it
        (taxjson-brokerage --split-evidence-out, which takes the key off
        the row before the books see it); else {} and the row is the
        base's, key for key. A fault of its own is the evidence FAILED
        (the second reading then says it did not run), never the parse's."""
        if not self.split_evidence:
            return {}
        from taxjson.lib import listing_evidence as LP
        try:
            text = self._evidence(row, lineno, currency, symbol, n=held, q=received)
        # Any fault of the evidence code, taxjson's own error classes too
        # (they derive straight from Exception): the check must never stop
        # or change the run.
        except Exception:                   # noqa: BLE001 (the check must never stop or change the run)
            text = LP.FAILED
        return {LP.EVIDENCE_KEY: text}

    def _parse_dividend(self, row, currency, desc, lineno):
        """Questrade DIV row: cash dividend on a security. Net Amount holds
        the dividend value (currency-of-the-row); Gross is typically 0.

        Symbol resolution (see _resolve_symbol): an internal code
        ('S098765', a transferred-in security) or a dotted dividend code
        ('.SAMPLP' — the issuer's dividend on a position held as SAMPLQ on the
        NYSE, paid in USD; the row's own currency would yield SAMPLP.US,
        wrong on both axes) is rebound to the TRADED symbol+currency of
        the same security, which the user's ticker.map then folds into
        the canonical identity. A real ticker is kept. The currency
        field on the transaction stays the dividend's own currency so
        the user knows how it was paid.
        """
        # Sign-preserving (schema convention): the Dividends activity
        # type also carries NON-RES TAX WITHHELD debits, reversals, and
        # ROC reversals as NEGATIVE Net Amounts. abs() booked all of
        # those as positive income (and a ROC reversal as a second ACB
        # reduction); keeping the sign lets downstream summing net them
        # out and honors tx_roc_adjust's signed-amount contract.
        net = self._num(row, 'Net Amount', lineno)
        if abs(net) < 1e-9:
            return None  # informational row with no cash flow
        dt = self._date(row, 'Transaction Date', lineno)
        date = dt.strftime("%Y-%m-%d")
        time = dt.strftime("%H:%M:%S")
        symbol_raw, suffix_currency = self._resolve_symbol(row, currency,
                                                           lineno)
        symbol = self.apply_currency_suffix(symbol_raw, suffix_currency) if symbol_raw else ''
        # Surface the share count and implied per-share rate so the
        # dividend record reconciles against the T5 / per-share rate
        # check. Questrade encodes the count as "ON <N> SHS" in the
        # description (matches the Open Text 150 SHS / Freehold 3000
        # SHS / etc. real samples). Falls back to qty=price=0 when the
        # pattern doesn't match — same as today's behavior.
        if is_roc_description(desc):
            # Reuses the symbol resolution above (internal-code and
            # cross-listing repair) — ROC reduces the SAME pool the
            # dividends belong to.
            return self.tx_roc_adjust(symbol=symbol, currency=currency,
                                      date=date, desc=desc, amount=net)
        qty, price = _parse_div_qty_rate(desc, net)
        # A substitute payment ("SUBST PAY ... IN LIEU OF DIVIDEND") is
        # its own income kind, paid by a Canadian dealer (re-audit
        # A2-0098; characterize/income_dating applies CA-INC-03 / US-INC-01).
        pil = bool(PIL_DESC_RE.search(desc))
        tx = {
            'action': 'DIVIDEND_IN_LIEU' if pil else 'DIVIDEND',
            'date': date,
            'time': time,
            'date_settle': date,
            'symbol': symbol,
            'quantity': qty,
            'currency': currency,
            'price': price,
            'net_amount': net,
            'gross_amount': net,
            'type': 'dividend_in_lieu' if pil else 'dividend',
            'description': desc,
            'account': self.DEFAULT_ACCOUNT,
        }
        if pil:
            tx['dealer_country'] = 'CA'
        # "DIST ON ... REC mm/dd/yy": the record date and the
        # distribution label, as neutral facts (characterize/income_dating).
        tx.update(income_facts_from_description(desc))
        return tx

    def _parse_transfer(self, row, currency, lineno):
        """Questrade TF6 row: asset transfer in or out. Quantity is signed
        (+ for transfer-in, − for transfer-out).

        Two fields need recovering from elsewhere:
          - Symbol. The TF6 Symbol column is often an internal Questrade
            code (e.g. X000002); it is looked up from a trade row of the
            same security (see _resolve_symbol). Without this the
            transferred position lands under e.g. X000002.US instead of
            SAMPLA.US. A real ticker on the row is kept.
          - Cost basis. The TF6 Net Amount column is 0; Questrade puts
            the transferred-in book value (ACB) in the description as
            "TRANSFER BOOK VALUE <amount>". It's parsed from there; a
            transfer-in without it is reported (taxable accounts).

        taxjson-brokerage's --transfers flag controls whether these
        reach the gains engine."""
        qty_signed = self._num(row, 'Quantity', lineno)
        if abs(qty_signed) < 1e-9:
            return None  # cash-only journal, not a security transfer
        desc = row.get('Description') or ''
        dt = self._date(row, 'Transaction Date', lineno)
        date = dt.strftime("%Y-%m-%d")
        time = dt.strftime("%H:%M:%S")

        # A transferred OPTION (audit S062-14): the contract identity and
        # the x100 multiplier come from the description, exactly as on
        # the Buy/Sell/EXP path — the Symbol column (QZSL16Oct26C62.50)
        # put the transfer and the later close on two symbols.
        opt = self.parse_option_from_description(desc)
        if opt:
            symbol = self.apply_currency_suffix(
                self.format_occ_symbol(opt['right'], opt['base'],
                                       opt['expiry'], opt['strike'],
                                       where=self._where(lineno)),
                currency)
        else:
            # An internal code no trade resolves is warned about (and
            # kept) by _resolve_symbol.
            symbol_raw, suffix_currency = self._resolve_symbol(
                row, currency, lineno)
            symbol_raw = symbol_raw.replace(' ', '.')
            symbol = (self.apply_currency_suffix(symbol_raw, suffix_currency)
                      if symbol_raw else '')

        # Cost basis: prefer the "BOOK VALUE" note in the description;
        # fall back to the Net Amount column when it isn't present.
        net = abs(self._num(row, 'Net Amount', lineno))
        m = _BOOK_VALUE_RE.search(desc)
        if m:
            net = parse_strict_number(m.group(1), field='TRANSFER BOOK VALUE',
                                      where=self._where(lineno))
        mult = float(self.OPTION_MULTIPLIER) if opt else 1.0
        price = (M.units(net / (abs(qty_signed) * mult), 8)
                 if abs(qty_signed) > 1e-9 else 0.0)
        tx = {
            'action': 'TRANSFER',
            'date': date,
            'time': time,
            'date_settle': date,
            'symbol': symbol,
            'quantity': qty_signed,
            'currency': currency,
            'price': price,
            'net_amount': net,
            'gross_amount': net,
            'account': self.DEFAULT_ACCOUNT,
            # Carried like every other row so a description-keyed
            # --security-overrides rule reaches transfers too (audit
            # R1-69: the override moved the trades and dividends of a
            # mislabelled listing but not its transfer-in).
            'description': desc,
            # Popped by parse_file (the no-book-value report).
            '_book_value': bool(m) or net > 0,
        }
        if m:
            # The broker's STATED book value: evidence the run may book
            # as the incoming shares' cost (lib/transfer_in) — the Net
            # Amount column never is.
            tx['book_value'] = net
        if opt:
            tx['multiplier'] = mult
            tx['contract_size_basis'] = 'assumed'
        return tx
