"""`tjs tax-logic`: a short, plain statement of every rule taxjson
applies for one country, with the project's own settings filled in.

tax-logic is the SPEC the code is compared against. Each statement is a
``Rule`` with a stable id (``CA-...`` in the Canada section, ``US-...``
in the United States section). Ids are never reused: a retired id goes
in ``tests/tax_rules/retired.txt``. A change in tax logic changes (or
adds) a Rule here, in the right country's section, and a test that pins
it carries the id:

    from taxjson.rules import ids as R
    from tax_rules import rule, rule_absent
    @rule(R.CA_SL_02)                        # pins a Canada statement
    @rule_absent(R.CA_SL_02, country="usa")  # same book, US: must NOT apply

``scripts/check_tax_rules.py`` (a CI stage) fails on an unknown id, a
Canada-tagged test that drives the US engine (or the reverse), a rule
with no test that is not in the shrink-only baseline, and a setting
that no rule and no ``NON_RULE_SETTINGS`` entry names.

API:
- ``rule_sections(country, settings)`` -> [(title, [Rule])] with the
  settings in force filled in.
- ``sections(country, settings, ids=False)`` -> [(title, [str])]: the
  rendered bullets (Rules marked ``cont`` join the previous bullet).
- ``render(country, settings, width=None, ids=False)``: the plain text
  (wrapped at the house width, lib/out);
  ``ids=True`` prefixes each statement with ``[ID]``.
- ``catalog(country=None)`` -> {id: Rule} over every settings variant
  (``VARIANT_AXES``): the full set of ids the checker knows.
- ``rule_country(id)`` -> "canada" | "usa" from the id's prefix.
- ``PARTITION_RULES``: the rules that must carry a @rule_absent test.
- ``ENGINE_RULES``: the rules an engine decision record names (check 12
  counts one cited only where engine code names its constant).

Settings are read through the SAME resolvers the engine uses
(lib/country.resolve_tax_date / foreign_roc_mode / futures_settle_mode,
lib/pipeline.option_timing_from_settings), so the text cannot describe
a value the engine reads differently or refuses (partition SPEC-12). An
unknown country raises (lib/country.canonical_country) — it is never
rendered as Canada.

Keep it short: this is the summary, docs/tax-rules.md and REFERENCES.md carry
the detail.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from taxjson.project.settings import as_settings
from taxjson.lib import country as _C
from taxjson.rules import ids as R

Section = Tuple[str, List[str]]


@dataclass(frozen=True)
class Rule:
    """One statement. `keys`: the [settings] keys (or config paths) the
    statement, and the code behind it, depend on. `cont`: rendered on
    the same bullet as the previous Rule (a multi-claim sentence split
    so each claim has its own id)."""
    id: str
    text: str
    keys: Tuple[str, ...] = ()
    cont: bool = False


RuleSection = Tuple[str, List[Rule]]

_TT_DATES = (
    "A .tt transaction line's date is both its trade and settlement date unless "
    "`settled=YYYY-MM-DD` supplies the settlement date, or "
    "`traded=YYYY-MM-DD` supplies the trade date on a line led by settlement "
    "(never both tokens). `taxjson-convert-tt` leads trades with the project's "
    "tax_date and preserves the other date in that token. Income, withholding "
    "and fee lines lead with their pay date and accept settled=, not traded=. "
    "OPENING has its separate snapshot and acquisition dates.")

_UNTIMED_ORDER = (
    " For stock trades explicitly marked as having no broker clock (RBC, or "
    "a .tt no_clock=file token), bounded replays compare permutations of "
    "each mixed day, starting buy-first and sell-first. The export's order stays, but "
    "an ATTENTION names a day that changes annual gains, loss denials or "
    "held cost, or that the bounded replay could not verify. Equal readings "
    "are quiet; this check does not establish the actual trade order.")

# CA-DATE-18 / US-DATE-17 where the files are downloads (TJ-6290, TJ-1270).
_DOWNLOADS_ORDER = (
    "Rows of ONE account at one moment that come from different input files: "
    "where several downloads of one broker account hold rows of it, the order "
    "the downloads list them in, a row two of them hold being one row. A "
    "download that holds every one of them gives the order; else an order that "
    "agrees with each of them and with the days each covers. A download whose "
    "dates do not show whether it lists the newest first (one of that day "
    "alone) is read as the account's others list, and moves no row unless the "
    "days covered or the other lists rule out the other reading. An order is "
    "not taken that puts first the rows such a file lacks (it was made before "
    "the day was over), nor one that such a file, read so, contradicts. "
    "Files that name no account in common are one account's downloads for "
    "certain where they overlap as copies or a broker's own id is in both; "
    "one trade alike in both can be two accounts', so their lists are not "
    "joined into one order. Where "
    "the downloads do not settle the order, or no order holds them all, the "
    "rows follow the files' name order (a.tt before b.tt), as any other rows "
    "do, and an ATTENTION names two trades of a security that are not settled, "
    "or that only the days covered settle, where the other order can move a "
    "gain. A security keeps the files' name order too, with no ATTENTION, "
    "where these downloads cannot tell its day: another export has rows of it "
    "at that moment, two broker accounts trade then and one of the downloads "
    "holds one of them alone, or two tickers that the books join as one "
    "security (a ticker.map line, a rename) both trade then. "
    "Coinbase and Kraken fills go by the UTC instant their exports state")

_CA_EXCHANGE_ACQUISITION = (
    " An elected share exchange booked as a cost carry-over (CA-CORP-04; a "
    "registered account's merger) acquires the received shares on the exchange "
    "date, in the units actually received. These shares can replace a loss on "
    "the received property when held at day 30. A pure ticker change or split "
    "acquires nothing; the acquired company's old shares and the acquirer's "
    "shares remain distinct property. A registered or affiliated account counts, "
    "through a merger or a ticker change, the shares its own row of the event says "
    "it received, and that row's election says whether it exchanged them (the "
    "event's election where the row names none). One that held the old shares of a "
    "merger whose accounts' rows give different ratios, with no row of its own, "
    "counts them at the event's holdings-weighted ratio (CA-CORP-13) where the run "
    "files every figure alike at the lowest and the highest ratio the rows give; "
    "where one differs the run stops and names the row to add. A listed call on the "
    "old shares through such a merger, open at day 30, is counted at that ratio too, "
    "with a Warning: no row states the contract's adjusted deliverable.")

# Split rows the books read as several splits where the rows may report one
# (lib/split_readings, backlog TJ-6145): one wording for CA-CORP-12 and
# US-CORP-13.
_SPLIT_OTHER_READING = (
    " Split rows booked as several splits that may be one, each account at "
    "the shares its own row delivered, stay booked as the several; the run "
    "says the other reading and the units each gives, and no figure changes.")

_CA_MERGER_HOLDINGS = (
    " The holdings are each account's as the pool books them: every earlier "
    "split on the date it is applied, a trade settling after a split in "
    "post-split shares, an earlier merger at each account's own ratio. Each "
    "account's own long position (what its broker's close marks are read "
    "against) takes its own ratio, a marked short the event's, as its pool "
    "does; a pool whose delivery differs from those positions' is said.")

# The rows a commission refund comes on and what names its trade: facts of
# the parsers, one wording for CA-ACB-COMMREFUND and US-BASIS-COMMREFUND
# (backlog TJ-5689).
_COMMREFUND_ROWS = (
    "an IB Commission Adjustments row naming the trade; an RBC or Questrade "
    "trade-rebate row under a cash activity, which is no income and no "
    "deposit")
_COMMREFUND_NO_TRADE = (
    " An IB refund that names no single trade stays a separate fee, with a "
    "note. An RBC or Questrade rebate row names its trade only when it names "
    "a security that has exactly one trade in the account's exports on or "
    "before its date, with a commission at least the refund and in its "
    "currency. A trade, for that count, is every row of the security in "
    "that broker account that books shares or carries a commission (an "
    "assignment's leg, a reinvested dividend, a transfer too); only a "
    "purchase or a sale takes a refund. Any other is left UNBOOKED for a "
    ".tt line, never booked by its amount alone.")

_US_SHORT_HOLDING = (
    " For stock shorts, the same-security taxable lots in all supplied own "
    "accounts determine the section 1233 quantities: a gain is short-term up "
    "to the young holdings at short-open plus acquisitions before close; a "
    "loss is long-term up to holdings older than one year at short-open. "
    "Affected young lots restart their holding period at the earlier short "
    "closing delivery or their own disposal, in acquisition order up to the short's "
    "quantity. A covering purchase consumes its place in that acquisition order; "
    "it does not restart unrelated later purchases. The recorded settlement date "
    "stands for delivery on a cash cover; a direct delivery uses its move date. "
    "Splits, renames and own lot moves preserve these allocations; "
    "a wash holding-period carry cannot predate the restart. Spouse/affiliated "
    "ownership, puts treated as shorts and arbitrage exceptions are not "
    "modelled; ordinary written options retain their section 1234 treatment. "
    "The security identity is the one established by the books and ticker.map.")

_CA_GIFT_SCOPE = (
    "Moving coins between your own wallets is not a sale. A gift to someone "
    "other than your spouse or common-law partner, or a payment in crypto, "
    "is a sale at fair value. A gift to a spouse or common-law partner is "
    "not modelled; the gift decision does not implement the cost rollover "
    "or election out (docs/limits.md).")

_CRYPTO_MATCH_LIMIT = (
    " If competing transfer groups cannot be resolved within the matching "
    "limit, the run stops for review instead of inferring a network fee.")

_US_CLOSE_EVIDENCE = (
    "The broker's CLOSE code never opens a new position in a share or "
    "option trade: backed units close normally under FIFO, while the "
    "unbacked part closes an automatic unknown-cost or unknown-proceeds "
    "opening and is reported by hand, outside the totals. A C;O order "
    "with nothing to close at its start is unknown as a whole; with "
    "backing it may open the excess. Futures and assignment rows keep "
    "their separate handling. ")

# The settings each country's text branches on, with every value that
# changes a statement. catalog() renders every combination. YEAR stands
# for "a year is set": variants() renders it as the sample project year.
YEAR = "YEAR"
VARIANT_AXES: Dict[str, Dict[str, Tuple[Any, ...]]] = {
    _C.CANADA: {
        "tax_date": ("settle", "trade"),
        "option_premium_timing": ("grant", "close"),
        "option_grant_timing_since": (None, YEAR),
        "option_buyback_loss_superficial": (False, True),
        "futures_settle": ("trade", "next_day"),
        "foreign_return_of_capital": ("dividend", "acb"),
        "transfers_as_acquisitions": (False, True),
    },
    _C.USA: {
        "tax_date": ("trade", "settle"),
        "futures_settle": ("trade", "next_day"),
        "transfers_as_acquisitions": (False, True),
    },
}

# [settings] keys that change no tax rule, each with its reason. Every
# key in lib/country.SETTING_COUNTRY must be named by some Rule.keys or
# listed here (scripts/check_tax_rules.py).
NON_RULE_SETTINGS: Dict[str, str] = {
    "year": "which year is reported",
    "prior_year_record": "a file path for the handoff check",
    "inputs_dir": "where the broker exports are read from (a folder path)",
    "holdings_dir": "where sanity finds the positions snapshots",
    "exports_dir": "where the newest year copies files for other tools",
    "tobase_map": "where the tobase.map every year shares is (a file "
                  "path; its pairs are CA-XLIST-06's)",
    "source_currencies": "which FX rate series are fetched",
    "cross_asset": "retired; warned about and ignored",
    "leaps_months": "the LEAPS views' cut-off; no tax figure reads it",
    "benchmark": "the symbol `tjs technicals` measures beta and alpha "
                 "against (a market statistic); no tax figure reads it",
    "log_keep": "how many logs of each command logs/ keeps; no tax "
                "figure reads it",
    "requires_taxjson": "the oldest taxjson that runs the project; an "
                        "older one refuses it (no tax figure reads it)",
}


# Rules the owner named as the Canada/US partition: each needs a
# @rule_absent test (the same synthetic book under the other country
# must NOT apply it). scripts/check_tax_rules.py enforces it, with a
# shrink-only tests/tax_rules/baseline-unpaired.txt for the pairs not
# written yet. Add a rule here when a Phase-B fix makes it one country's.
PARTITION_RULES = frozenset({
    # Canada
    R.CA_INKIND_02,    # in-kind contribution booked as a sale (US: warned)
    R.CA_SL_01,        # s.54 window on settle dates
    R.CA_SL_02,        # s.54 still held at the end of day 30
    R.CA_SL_05,        # a long call replaces the shares (enforced)
    R.CA_SL_18,        # ALLOWLOSS: a filing position on one denial (US: US-WASH-25)
    R.CA_ACB_01,       # s.47 average cost across accounts
    R.CA_ACB_07,       # s.40(3) deemed gain on ROC beyond ACB
    R.CA_ACB_08,       # s.90(1) foreign ROC as a dividend (IB)
    R.CA_OPT_01,       # s.49(1) grant timing
    R.CA_RPT_01,       # T1135
    R.CA_FX_07,        # fx-cash s.39(1.1) $200 exemption
    R.CA_FX_04,        # futures P/L on average cost
    R.CA_STKDIV_01,    # stock dividend: $0 acquisition (counts for s.54)
    R.CA_ACB_12,       # manual missing-history loss check on settle dates
    R.CA_OPEN_01,      # opening balance: pooled, not a purchase (US: lot dates)
    R.CA_XLIST_03,     # a broker's CAD/USD currency journal joined (US: transfer legs)
    R.CA_XLIST_05,     # cross-listing loss radar: still held at day 30 (US: none)
    R.CA_XLIST_06,     # tobase.map: the interlisted master's pairs (US: not read)
    R.CA_OPEN_02,      # opening cost at the snapshot day's BoC rate (US: USD only)
    R.CA_CRYPTO_02,    # stablecoins as US-dollar cash
    R.CA_DATE_01,      # settle-date tax year by default
    R.CA_CORP_11,      # a registered plan's defaulted spin-off counts for s.54 (US: not a wash purchase)
    R.CA_CTRY_02,      # US-only settings/commands/flags refused
    R.CA_CTRY_03,      # base currency CAD
    R.CA_INC_03,       # s.260 payment in lieu as a dividend (D3)
    R.CA_INC_DATE_ROC_TRUST,  # trust ROC on the record date (D4)
    R.CA_INC_DATE_TRUST,      # trust distribution by record date (D5)
    R.CA_INC_06,       # T5 box 18 capital-gains dividends (map; R1-62)
    R.CA_AMT_01,       # minimum tax (s.127.5) and `tjs amt`
    R.CA_AMT_04,       # s.120.2 carryover recovered in the estimate
    R.CA_CARRY_01,     # close-year records the net capital loss + AMT
    # United States
    R.US_INKIND_01,    # contribution in kind warned, not booked (CA: a sale)
    R.US_WASH_01,      # §1091 window on trade dates
    R.US_WASH_06,      # no still-held test
    R.US_WASH_22,      # a replacement sold before the loss still washes
    R.US_BASIS_05,     # an own-account move carries the lots (CA: s.47)
    R.US_WASH_12,      # a long call is a warning only
    R.US_WASH_25,      # ALLOWLOSS: a filing position on one disallowance (CA: CA-SL-18)
    R.US_HOLD_01,      # short-/long-term
    R.US_BASIS_01,     # FIFO per account
    R.US_OPT_01,       # §1234 close timing
    R.US_SEND_02,      # a gift is not a disposition for the donor
    R.US_RPT_01,       # Form 8949
    R.US_RPT_04,       # estimate: NIIT, standard deduction
    R.US_DATE_01,      # trade-date tax year by default
    R.US_CTRY_02,      # Canada-only settings/commands/flags refused
    R.US_CTRY_03,      # base currency USD
    R.US_FUT_01,       # futures P/L FIFO
    R.US_CRYPTO_02,    # stablecoins are property (CA: US-dollar cash)
    R.US_CRYPTO_08,    # under 1e-08 units is zero (CA keeps any amount)
    R.US_STKDIV_01,    # stock dividend: §307 basis spread, no §1091
    R.US_BASIS_04,     # manual missing-history loss check on trade dates
    R.US_OPEN_01,      # opening lot: its own date, never a replacement
    R.US_ROC_03,       # ROC with no shares held: not booked (CA books it)
    R.US_ROC_04,       # basis increase with no shares: not applied (CA: next ACB)
    R.CA_ACB_13,       # basis increase with no shares: next purchase's ACB
    R.US_WASH_18,      # §1256 contracts outside §1091 (CA denies)
    R.US_INC_DATE_RIC, # §852(b)(7) January dividends: warn + list (D8)
    R.US_CARRY_01,     # close-year records the ST/LT carryover (CA: one NCL)
    # Planning tools (partition COMMANDS-01/02/05)
    R.CA_PLAN_01,      # radar: settle dates, still-held rescue
    R.CA_PLAN_02,      # radar: a long call is a replacement
    R.US_PLAN_01,      # radar: the US engine's verdict, no rescue
    R.US_PLAN_02,      # radar: a long call is a note only
    R.CA_PLAN_05,      # rebuy: settle-date window, RRSP/TFSA buys deny
    R.US_PLAN_06,      # rebuy: trade-date window, IRA buys deny
})

# The rules an engine decision record names (PLAN step 11): the engine notes
# each record's rule as it makes it (compute_gains' `rules`, {decided row id:
# {record id: rule id}}), and characterize names its own through its
# `note_rule` callback. scripts/check_tax_rules.py check 12 counts one of
# these cited only where engine or characterize code names its constant
# (`R.CA_SL_01`), never by a comment, a docstring or a string, and never
# baselined; tests/_support/engine_rules.py refuses a test's assertion of any
# other rule on a record. A rule joins in the change that makes a record name it.
ENGINE_RULES: "frozenset[str]" = frozenset({
    # Canada: the superficial-loss solver (engine/ca/walk, denial)
    R.CA_SL_01,        # a loss's DISALLOW
    R.CA_SL_12,        # a written option's buy-back or grant loss denied (opt-in)
    R.CA_SL_18,        # ALLOWLOSS: the denial a filing position sets aside
    R.CA_SL_09,        # the addition to a replacement's ACB (registered: lost for good; affiliated: theirs)
    R.CA_SL_19,        # the addition placed where the position held at day 30 begins (moved, or waiting there)
    # Canada: the walk's own records (engine/ca/walk)
    R.CA_ACB_07,       # a return of capital beyond the ACB: a deemed gain
    R.CA_INKIND_02,    # an in-kind contribution: a sale at fair market value
    R.CA_INKIND_03,    # an in-kind contribution's loss denied for good
    # US: §1091 (engine/us/wash, trades, lot_store)
    R.US_WASH_01,      # a sale's disallowed loss
    R.US_WASH_05,      # a cover's disallowed loss
    R.US_WASH_09,      # the add to a replacement lot's basis
    R.US_WASH_27,      # a replacement short's proceeds cut (ASSUMED: §1091(d) by analogy)
    R.US_WASH_11,      # an IRA's replacement: permanent
    R.US_WASH_16,      # a spouse's or controlled corporation's replacement
    R.US_WASH_22,      # a replacement another account sold or covered before the loss; a retested row's disallowance
    R.US_WASH_25,      # ALLOWLOSS: the disallowance a filing position sets aside
    # US: the walk's own records (engine/us/walk)
    R.US_ROC_02,       # a return of capital beyond a lot's basis: a deemed gain
    R.US_CORP_05,      # a §356 exchange's boot: the gain recognized
    R.US_STKDIV_06,    # a stock dividend while short: the short grows (ASSUMED)
    # characterize: a foreign issuer's return of capital (characterize/foreign_roc)
    R.CA_ACB_08,       # booked as a foreign dividend (s.90(1))
    R.CA_ACB_09,       # booked as a cost reduction (Canada)
    R.US_ROC_01,       # booked as a basis reduction (US)
})


def _split_share_roots():
    """The split-share list in force (taxjson/data/markets.toml with the
    project's ticker.map SPLITSHARE lines)."""
    from taxjson.lib.markets import split_share_roots
    return split_share_roots()


def _index_option_roots():
    """US §1256 index option roots in force (lib/markets)."""
    from taxjson.lib.markets import index_option_roots
    return index_option_roots()


def _stable_text() -> str:
    """The USD stablecoins in force, and where the list lives."""
    from taxjson.lib.markets import usd_stablecoins
    return (", ".join(sorted(usd_stablecoins())) + " — market data "
            "shipped in taxjson/data/markets.toml, extended or overridden "
            "by ticker.map `STABLE SYMBOL USD|NO` lines; the run notes once "
            "per coin when the built-in list decided")


# A stock dividend posted while the position is short (CA-STKDIV-02,
# US-STKDIV-06; ASSUMED in both: no statute states the entry; TJ-5006).
_CA_STKDIV_SHORT = (
    "A stock dividend received by an account that is short the security is "
    "the short seller's to make good: the lender is owed the new shares, so "
    "the short grows by them and its proceeds stay as they were. Nothing is "
    "acquired and nothing covered: no gain is booked until the short is "
    "covered, over all the shares then owed; the row is no purchase for the "
    "superficial-loss rule and no share held 30 days after a loss, and it "
    "asks for no declared amount (a value on it is not proceeds). The run "
    "says so in an ATTENTION line; a row that is shares you bought is "
    "entered as a purchase. The account that received the row decides, by "
    "its own position at the row as its own books read it: another "
    "account's short never makes a holder's receipt the short's, and "
    "another account's holding never makes a short's row a receipt, so the "
    "books pooled across your accounts read each row as its account's books "
    "do (there the shares owed leave the pool's units at no proceeds and "
    "with no gain or loss). An account that holds the security and also has "
    "a sale its broker marked short has the row booked as shares received, "
    "and an ATTENTION line names the short. A row posted with no short "
    "open, after the account bought back a short that was open on the "
    "row's ex-dividend date (with only a record date, on that date), "
    "while it held no shares on that date (a short its broker marks is "
    "read apart from the shares held, as the books pool it; held shares "
    "beside a marked short bought back since keep the row as shares "
    "received, and an ATTENTION line names that short), is "
    "that short's obligation, which its cover did not include: it is "
    "booked as no shares (nothing acquired, no purchase for the "
    "superficial-loss rule, no declared amount asked). The decision is "
    "made from the rows alone, once, and the gains run, the "
    "[[distributions]] sizing, tjs list, tjs t1135, tjs wash-radar, the "
    "holdings report and the $0-cost lists follow it (the gains files "
    "name the row under stock_dividends_after_cover). Never in a "
    "registered account, which cannot be short: a sale with no purchase "
    "before it there is missing history, and the row is shares received. "
    "What delivering the shares cost is "
    "the row's delivered_cost (a .tt line's delivered_cost=AMOUNT): a "
    "cost of closing that short, booked on the purchase that bought it "
    "back (the last one, where several did), in that account and on that "
    "date; it lowers that cover's gain, never the cost or the units of "
    "shares held, and the cover with it is what the superficial-loss rule "
    "reads (a net loss is denied where the account buys the shares back "
    "within 30 days and holds them, as any cover's loss is). Without it an "
    "ATTENTION line names the row, the short, the cover and that one "
    "line. Where the cover's tax year is not the row's, the cost lowers "
    "the earlier year's gain and an ATTENTION line names both years and "
    "tjs check-filed. Where the books pooled across accounts read the "
    "purchase as no cover (another account holds the shares), the cost "
    "is booked in the account's own books and not in the pooled ones, "
    "and an ATTENTION line on the run's console says so. A "
    "delivered_cost on any other stock dividend row is not booked "
    "and is said. With neither date on the row nothing tells whether a "
    "short owed it: the row is booked as shares received at $0 "
    "(CA-STKDIV-01), and where the account covered a short within the 90 "
    "days before it an ATTENTION line says the row may be that short's. "
    "ASSUMED: the Act "
    "and the CRA's folios state no entry for it; a $0 purchase, the row's "
    "own shape, would cover that many shares for nothing, or leave shares "
    "held that were never received.")
_US_STKDIV_SHORT = (
    "A stock dividend posted while the position is short is the short "
    "seller's to make good: the lender is owed the new shares, so the short "
    "lots sold before the entitlement date (with no date on the row, every "
    "open one) grow by them pro rata, their proceeds and dates as they "
    "were. Nothing is bought and nothing covered: the gain is booked when "
    "the short is covered, over all the shares then owed; the row is no "
    "purchase for the wash-sale rule, and the cover buys no share past the "
    "enlarged short. The run says so in an ATTENTION line; a row that is "
    "shares you bought is entered as a purchase. Where no open short was "
    "sold before the entitlement date, a second ATTENTION line says the row "
    "was booked on the open shorts all the same. The position is short "
    "when the account holds no share of the security and a short is open. "
    "A row posted with no short open and no share entitled to it, where "
    "the position was short on the entitlement date (the ex-dividend "
    "date; with only a record date on the row, that date, taken as the "
    "entitlement date as US-STKDIV-01 takes it) and a purchase on or "
    "after that date bought the short back, is that short's obligation, "
    "which its cover did not include: it is booked as no shares (no lot, "
    "no purchase for the wash-sale rule). The decision is made from the "
    "rows alone, once, and the walk, the wash-sale pre-pass, the "
    "[[distributions]] sizing, tjs list, tjs wash-radar, the holdings "
    "report and the $0-cost lists follow it (the gains files name the row "
    "under stock_dividends_after_cover). Never in a registered account, "
    "which cannot be short: a sale with no purchase before it there is "
    "missing history, and the row is shares received. Shares "
    "entitled to it come first: a position not short on that date, or "
    "units that arrived since with a date of their own (an opening whose "
    "lot date is before it, a lot moved in from another account, a "
    "spin-off's or an exchange's shares), leave the row to the lots the "
    "walk finds. What delivering the shares cost is the row's "
    "delivered_cost (a .tt line's delivered_cost=AMOUNT): a cost of "
    "closing that short, booked on the purchase that bought it back (the "
    "last one, where several did) over the units it covers, in that "
    "account and on that date; it lowers that cover's gain, never the "
    "basis of a lot, and the cover with it is what the wash-sale rule "
    "reads (a net loss is disallowed where the stock is sold short again "
    "within 30 days, as any cover's loss is). Without it an ATTENTION "
    "line names the row, the short, the cover and that one line. Where "
    "the cover's tax year is not the row's, the cost lowers the earlier "
    "year's gain and an ATTENTION line names both years and tjs "
    "check-filed. A "
    "delivered_cost on any other stock dividend row is not booked and is "
    "said. With no entitlement date on "
    "a $0 purchase (US-STKDIV-03), whose warning also says, where the "
    "account covered a short within the 90 days before it, that the row "
    "may be that short's. ASSUMED: no Code section or IRS publication "
    "states the entry; a $0 purchase, the row's own shape, would cover "
    "that many shares for nothing, or leave shares held that were never "
    "received.")
# A stock dividend's entitled shares given up in a §356 exchange before
# the pay date (US-STKDIV-05's last sentences; TJ-4987).
_US_STKDIV_EXCHANGED = (
    " Entitled shares given up in a §356 exchange in that time keep their "
    "part the same way: the shares received for them give up that share of "
    "the basis they carried (the boot gain recognized stays), and where "
    "those shares are no longer the lot the exchange booked (sold or split "
    "since, a wash sale's addition, a fraction paid in cash, an unknown "
    "cost) the new shares are booked at $0 and an ATTENTION line names the "
    "amount.")


# Rename rows that cannot all be true (CA-ACB-RENAME, US-BASIS-RENAME: one
# text, the rule is the same; TJ-5283).
_RENAME_ROWS = (
    " Rename rows (a broker's row, a .tt SPLIT line) that cannot all be "
    "true stop the run the same way, each named by its file and line: one "
    "holding renamed to two symbols on one day or within a week, the "
    "symbols read as ticker.map maps them.")

# What a ticker change does to the option contracts on the old ticker
# (CA-ACB-RENAME, US-BASIS-RENAME: one text, the rule is the same; TJ-5008).
_RENAME_OPTIONS = (
    " An account holds OLD when its books carry OLD, or an option contract "
    "on OLD still open at the date (bought or written; one closed or "
    "expired before it is no holding). Each option contract on OLD the "
    "account still holds at its rename row (bought or written, not expired "
    "before it) moves that day to the same expiry, right, strike and market "
    "on NEW, premium and dates carried, no disposition. A contract closed "
    "or expired before the row stays; one with a rename row of its own "
    "within a week is left to that row; the same contract opened again "
    "after an earlier change is a new position, moved by the next change. "
    "While units the event moved are left in the account (bought or "
    "written), every row after the change under that contract's OLD "
    "symbol is the same contract the broker still names by its old root, "
    "booked as NEW whatever late= says: a close (a sale or buy-to-close, "
    "an expiry, an assignment or exercise and its share leg), an "
    "addition, and a close of more than the account holds, whose excess "
    "opens a written (or bought) position on NEW with an ATTENTION line "
    "naming the row and the excess. A note names the rows and `tjs "
    "renames` lists them under the contract's event. Only the units the "
    "event moved count (with the rows under OLD so booked): each close "
    "under either root takes from them and a purchase under NEW adds "
    "none, so once they are closed a row under the OLD symbol is a late "
    "row and follows late= as a share's does, even when the account has "
    "opened the NEW contract again.")
# A year end read on the date basis the engine does not walk in
# (CA-RPT-07, US-RPT-13; TJ-4984, TJ-5132).
_YE_CROSSING = (
    " Every row of the year on those dates is in the year-end figure, "
    "whatever row of the next year stands before it in the engine's order. "
    "Where one position's own rows cross the two date orders (a row of "
    "the next year touches it before a row of the year does: a trade, a "
    "split, a ticker change), its year-end figure is not exact: an "
    "ATTENTION line names the position.")


def _evening_roots():
    """Option roots with a Cboe evening session in force (lib/markets)."""
    from taxjson.lib.markets import evening_session_roots
    return evening_session_roots()


def _corp_list(s: Dict[str, Any]) -> List[str]:
    """[settings] corporate_distributions as the engine reads it."""
    from taxjson.characterize.income_dating import SETTING_CORPORATE, _symbols
    return list(_symbols(s.corporate_distributions, SETTING_CORPORATE))


def _ric_list(s: Dict[str, Any]) -> List[str]:
    """[settings] ric_january_dividends as the engine reads it."""
    from taxjson.characterize.income_dating import parse_ric_entries
    return [f"{a} {b}".strip() for a, b in
            parse_ric_entries(s.ric_january_dividends)]


def _options(country: str, settings: Dict[str, Any]) -> Dict[str, Any]:
    """The engine's own reading of the option settings."""
    settings = as_settings(settings)
    from taxjson.lib.pipeline import option_timing_from_settings
    return option_timing_from_settings(settings.replace(country=country))


def _transfers_as_acquisitions(settings: Dict[str, Any]) -> bool:
    """[settings] transfers_as_acquisitions, as the engine reads it."""
    settings = as_settings(settings)
    from taxjson.lib.pipeline import transfers_as_acquisitions
    try:
        return transfers_as_acquisitions(settings)
    except ValueError:
        return False


def _sheltered_elections(settings: Dict[str, Any]) -> str:
    """[settings] sheltered_elections, as the corp-actions stage reads
    it (lib/corp_actions.sheltered_elections_mode); a value it refuses
    raises ValueError, as `run` does."""
    from taxjson.lib.corp_actions import sheltered_elections_mode
    return sheltered_elections_mode(settings)


def _sheltered_corp_rule(rid: str, mode: str, plans: str, loss_rule: str,
                         units: str) -> Rule:
    """CA-CORP-11 / US-CORP-12: a sheltered account's spin-off or merger
    — each country's own plans and loss rule, the same booking."""
    why = ("No tax is computed inside the account and nothing taxable "
           "reads its cost: an in-kind move in or out is valued at fair "
           "market value on its date, and the " + loss_rule + " counts "
           "the account's units, never their cost — the cost only shows "
           "in the holdings view.")
    if mode == "ask":
        return Rule(rid,
                    "A spin-off or merger in " + plans + " is asked like "
                    "a taxable account's (sheltered_elections = \"ask\"); "
                    "the election sets only the cost the holdings carry. "
                    + why, keys=("sheltered_elections",))
    return Rule(rid,
                "A spin-off or merger in " + plans + " is booked without "
                "asking (sheltered_elections = \"zero\", the default): "
                "the spun-off shares at $0 cost with the parent keeping its "
                "whole cost, a merger's new shares taking the old shares' "
                "cost; one Info line per run names each, and it is never "
                "pending. " + why + " " + units + " An election saved with "
                "`tjs elections` wins.", keys=("sheltered_elections",))


def _ownership(country: str) -> List[Rule]:
    """What a project of this country refuses: built from the
    lib/country tables, so the statement cannot drift from them."""
    other = _C.other_country(country)
    ctry = R.CTRY["CA" if country == _C.CANADA else "US"]
    keys = sorted(_C.owners(_C.SETTING_COUNTRY, other))
    cfg = sorted(_C.owners(_C.CONFIG_COUNTRY, other))
    cmds = sorted(_C.owners(_C.COMMAND_COUNTRY, other))
    # A one-country VALUE of a two-country flag (FLAG_VALUE_COUNTRY,
    # "--foreign-roc dividend") reads as the flag with that value.
    flags = sorted(list(_C.owners(_C.FLAG_COUNTRY, other))
                   + [f"{f} {v}" for (f, v), o
                      in _C.FLAG_VALUE_COUNTRY.items() if o == other])
    files = sorted(_C.owners(_C.PROJECT_FILE_COUNTRY, other))
    plans = [k for k in _C.PLAN_COUNTRY
             if _C.PLAN_COUNTRY[k] == other]

    def _cmd(c: str) -> str:
        name, _, var = c.partition(":")
        if name == "form-export":
            return f"`form-export --form {var}`"
        if var:
            return f"a `{name}` {var}"
        return f"`{name}`"
    other_name = _C.DISPLAY_NAME[other]
    parts = []
    if keys or cfg:
        parts.append(f"{other_name}-only settings ("
                     + ", ".join(keys + cfg) + ")")
    if cmds:
        parts.append(f"{other_name}-only commands ("
                     + ", ".join(_cmd(c) for c in cmds) + ")")
    if flags:
        parts.append("the flag" + ("s " if len(flags) > 1 else " ")
                     + ", ".join(flags))
    if plans:
        parts.append(f"the {other_name} account plans ([accounts.X] "
                     f"plan = " + ", ".join(plans) + ")")
    if files:
        parts.append(f"the {other_name}-only project file"
                     + ("s " if len(files) > 1 else " ")
                     + ", ".join(files))
    cur = _C.HOME_CURRENCY[country]
    return [
        Rule(ctry[0],
             f"The project's country is required ([settings] country = "
             f"\"{country}\"); taxjson never assumes one, and a spelling "
             f"other than canada, ca, usa or us is refused. Books built "
             f"under the other country (the country was changed) are "
             f"refused by every report until `tjs run` rebuilds "
             f"them.",
             keys=("country",)),
        Rule(ctry[1],
             "Refused in this project: " + "; ".join(parts) + ".",
             keys=tuple(keys) + tuple(cfg)),
        Rule(ctry[2],
             f"base_currency must be {cur} (the return is filed in {cur}).",
             keys=("base_currency",)),
    ]


def _local_tz(s: Dict[str, Any]) -> Optional[str]:
    """The zone crypto rows are dated in ([settings] local_timezone);
    None when the project names none (there is no default)."""
    tz = s.local_timezone
    return str(tz) if tz else None


def _tz_rule_text(s: Dict[str, Any]) -> str:
    tz = _local_tz(s)
    now = (f"this project: {tz}" if tz else
           "this project names none, so a crypto account stops the run "
           "until it does")
    return ("Crypto exchange rows are stamped in UTC and dated in the "
            "user's local time zone, [settings] local_timezone (outside a "
            "project the TAXJSON_LOCAL_TZ environment variable). It has no "
            "default: a project with a crypto account and no zone stops "
            "with a message naming the key (and this machine's zone as a "
            f"suggestion) — {now}. Changing it re-dates the rows and "
            "re-keys crypto sends. In the hour the clocks repeat when "
            "they fall back, the rows' local times are compressed into "
            "that hour in the order they happened, so a sale and a "
            "rebuy across the change stay in order.")


# CA-CARRY-04 and CA-CARRY-05 on the years a T1A carry-back went to (backlog
# TJ-4882; the owner's ruling of 2026-11-23).
_OWN_CLAIM = (
    "How much to claim is the taxpayer's: a [carryover] claimed entry for the "
    "year below that is what is applied (0 too), and the estimate says which it "
    "used; no entry, or one above it, applies the most. ")
_OLDER_LOCK = (
    "The balance that lock carried out is not the year's opening where the rows or the "
    "[carryover] claimed entry of a year since show its return can have applied some of it, "
    "or lost more, by over 5 cents: the estimate gives no carry-forward and `tjs close-year` stops, naming the "
    "years to close first (a balance you type is taken; a claim of 0, or a carry-back of the "
    "whole loss you state, leaves nothing to add or take off). Where every gain of those "
    "years a loss was left for has its claimed entry and the sales and claims leave the balance as it was, it is "
    "the opening, and that is said. Where "
    "these books hold no result of those years, or a sale with an unknown cost, the balance is "
    "used, and both commands say so. A year whose own lock opened on that balance and says who "
    "met the claims is not stopped again. ")
_BEFORE_BOOKS = (
    "Each dollar of a year's loss meets one claim. A claim under a year with no "
    "lock at or before it can have been met by a loss from before the books, "
    "carried forward, which no T1A made: where that and the project year's own "
    "carry-back give different figures, the ledger asks, whether or not a balance "
    "was typed, and [carryover] carried_back answers: the project year's entry (0, or "
    "what its T1A carries back, never above that year's own net capital loss, so 0 in a "
    "gain year) with `earlier`, what the claimed year's return, as first filed, applied "
    "of the losses before it; one without the other is refused. The lock records who met "
    "how much of each claim (`claims_met`): a part met is not met again, and what a claim "
    "grew by after a close is met only by a later loss (its own year's, said, when that "
    "year is closed again). The claimed year's own lock comes first: what it applied is "
    "what the earlier losses met, whatever another lock or an entry says. A lock with no "
    "such record takes no part of a claim no lock stands behind. An answer a lock recorded is read by every later year, whether "
    "or not its project still holds that year's rows. A claim no such record settles, read "
    "as applied whole by the claimed year's own return while the project year has a loss a "
    "T1A could have carried there, is said, not asked: the files of the two cases are the "
    "same. So is a claim in a [carryover] claimed table that names a year after the project "
    "year, since it can hold a later year's T1A. "
    "A year with no lock before these books' first sale, after a claimed year whose lock left "
    "part of the claim, can have carried back up to all that is left of it: it is asked about "
    "as a rebuilt year is, less what the locks after it carried back there. The lock marks a "
    "part no year is known to have met `open`: its own year closed again keeps its answer, and "
    "a later year is asked. Where a year is closed again on another answer for an earlier year "
    "with no lock, none of its own lock's record stands but the `earlier` amount you gave for "
    "a claim, which holds until you give another or an older lock says it, and the claims are read anew. "
    "A year with rows here and no taxable sale (a purchase, a "
    "dividend, a sheltered account's), or with no sale between two "
    "years that have some, is read as having no loss to carry back, and said where the project "
    "year's loss meets the claim. ")
_CARRY_BACK_YEARS = (
    "A T1A names the years a loss is carried back to: a by-target [carryover] "
    "carried_back entry (`{ 2022 = { 2021 = 40.00 } }`; each target one of the "
    "3 years before, with a claimed amount it does not exceed) or a lock's "
    "carried_back_to says them, and the ledger follows them. With neither, a "
    "carry-back meets the oldest claimed year first: for the project year the "
    "proposal for its T1A (the lock records the years; a by-target entry for "
    "the year says another split of the same total, checked once the earlier "
    "years are settled), for an earlier year one reading of several. Every "
    "reading of those years is folded: a known amount along each order of the "
    "claimed years in reach; for a year no lock checks, each of those cut "
    "after any year, down to nothing; every combination across the years; a "
    "reading that leaves a later lock short of its carry-back is dropped. "
    "Where the project year's carry-back, the loss it carries forward or the "
    "years its own carry-back goes to differ among them, the ledger says it "
    "can't tell, as above, until an entry says the years (a plain total says "
    "the amount only), each line it offers being one it takes; where they "
    "agree, nothing is asked; past 64 combinations it asks. No entry is set "
    "aside unfolded: one that changes the project year's figures is taken. "
    "The lock records the years and the answers, a later year's project reads "
    "them, and an entry that differs from the record is refused.")
_HANDOFF_PROPOSED_YEARS = (
    "Where that part, or the record's own carry-back by year, is `tjs "
    "carryover`'s proposal (the oldest claimed year first, another split "
    "open) and not years you gave, handoff says so.")


def _ca_t1135_rows() -> Rule:
    """What is a row of the T1135 (tjs t1135; lib/t1135_rows)."""
    return Rule(R.CA_RPT_19,
         "A property row is a position held long at some time in "
         "the year. A foreign position held only short in the "
         "year (a written option bought back or left to expire, "
         "a short sale covered) is an obligation, not property "
         "held: it is not a row and adds nothing to the "
         "per-country totals, and its cost amount is nil, so the "
         "threshold test is unchanged. It is named, and its gain "
         "or loss stays in the capital gains; so for a futures "
         "contract held only short, and for a Canadian issuer's "
         "shares held only short in an account outside Canada. A "
         "position held "
         "long at any time in the year keeps its row, with its "
         "whole gain for the year. A ticker change carries the "
         "row to the new symbol whole: its cost, and the year's "
         "income and gain under either ticker. A merger into "
         "shares already held does not: each security has its "
         "row, the old one's ending the year at nil, and so has "
         "a holding exchanged for shares that are not foreign "
         "property. A security held at no time in the year is "
         "not a row either: an income of the year on it (a "
         "dividend paid after the last sale) is named and stays "
         "on the return. One the books never held in any year "
         "keeps a row at no cost, since a purchase may be "
         "missing. A futures contract held long in one "
         "account and short in another is the long contract "
         "held, at its cost amount: the short never nets it "
         "away. A trade marked CLOSE that closes nothing in the files "
         "(CA-ACB-11) is named where it bears on the form. A purchase "
         "is read as the cover of a short from before the files and is "
         "not counted, but the year is worked out again with such "
         "purchases held long: where that total is over the threshold, "
         "or cannot be worked out, a total below it is not settled. So "
         "it is where a Canadian issuer's security held outside Canada "
         "has two or more such purchases, over every account of its "
         "pool, or one in an account in Canada beside one of another "
         "security: at the pool's average cost, one can hide what the "
         "other costs. (Not where one account outside Canada is all "
         "the pool.) "
         "It never takes back a filing required. A sale says the units "
         "were held until then: a row of unknown cost, a Canadian "
         "issuer's in an account outside Canada too.")


def _ca_t1135_country() -> List[Rule]:
    """The T1135 statements on a security's country: the order it is
    decided in (CA-RPT-02), what makes two holdings one security
    (CA-RPT-21), and a listed option (CA-RPT-22). Backlog TJ-4957."""
    return [
        Rule(R.CA_RPT_02,
             "A security's country is decided in this order, and the report "
             "says by which for each one (`country_source`). First, a "
             "ticker.map `T1135 SYMBOL COUNTRY` line: COUNTRY an ISO 3166 "
             "alpha-3 code, or CA/CAN/CANADA/EXCLUDE for not foreign "
             "property; a line outside that vocabulary stops the report. "
             "Then the issuer's data: the first two letters of the ISIN an "
             "export gives the security (Interactive Brokers' instrument "
             "section, for a stock or warrant row whose instrument it lists "
             "on the row's own market; a dividend row's ISIN), "
             "and tobase.map's issuer country (`country=` on a pair booked "
             "under the US listing of an issuer the interlisted master "
             "knows is domiciled outside Canada: a Bermuda issuer is BMU, a "
             "Swiss one CHE). Then learned: the same security's ISIN in "
             "another account of the project (CA-RPT-21). Last, assumed: the "
             "listing suffix. An ISIN that disagrees with the listing "
             "decides: a Canadian listing with another country's ISIN is "
             "foreign property under that country, a foreign listing with a "
             "Canadian ISIN is not foreign property; the report names such "
             "securities, with the line to add by someone who knows "
             "otherwise. An ISIN says where the issuer is registered; the "
             "form asks for its country of residence, which can differ (a "
             "company registered in one country and managed from another), "
             "and a T1135 line decides it then. A CUSIP alone does not say "
             "whether an issuer is American or Canadian and is not read. "
             "Nothing is picked where sources of one rank disagree (two "
             "ISINs of one security in the year, or in the years on either "
             "side of a year with none; an ISIN and tobase.map) or "
             "the ISIN's prefix is no country's (XS, EU): the security is "
             "counted as foreign property under `??` and named for review "
             "with the line to add, and while counting it the other way "
             "would move the total across the threshold the test is NOT "
             "RESOLVED and no verdict is given. A security an export calls a "
             "depositary receipt takes its own ISIN's country (the receipt "
             "is the property held) and is named for review, since the "
             "company behind it may be of another country. A receipt with a "
             "foreign ISIN is foreign property either way. One that is "
             "Canadian by its own ISIN (a Canadian issuer's receipt for a "
             "foreign company's shares) is not settled by it: it stays off "
             "the form as counted, the threshold test is worked out with it "
             "counted too, and the verdict stands only when both readings "
             "agree, NOT RESOLVED otherwise, with the T1135 lines that "
             "settle it. Nothing is looked "
             "up outside the machine. Crypto held on an exchange counts, and "
             "so does the cash such an account holds (CA-RPT-20). A T1135 "
             "line naming a listing a TOBASE line books under another symbol "
             "applies to that symbol, and a line that matches no symbol in "
             "the books is named in a warning, with the symbol it is booked "
             "as. Shares of a Canadian issuer (not foreign property by the "
             "order above), and the options on them, held long in an "
             "account whose custodian is outside "
             "Canada (taxjson.toml `[accounts.NAME] custodian_country`; "
             "unset, Canada) are property held outside Canada: a row of "
             "their own under the custodian's country, at that account's "
             "share of the ACB pooled over every taxable account (s.47: its "
             "units held long, the account's own short of the same security "
             "taking nothing off them, and the units of a trade marked CLOSE "
             "that closed a position from before the files counted neither "
             "way (CA-ACB-11; named: CA-RPT-19), at each moment the engine walks, at the end of the day "
             "where a row cannot be placed between its steps, times the "
             "pool's cost per unit: shares bought and sold in one day count "
             "while held); the same shares and options held in Canada are "
             "not foreign property.", cont=True),
        Rule(R.CA_RPT_21,
             "An ISIN, or a T1135 line, speaks for the security it was given "
             "for, in every account and through its ticker changes, and for "
             "no other. A holding of a symbol is one security from the day "
             "it is bought to the end of the day it is flat over every "
             "account of the project (a transfer out followed within 31 days "
             "by a transfer in continues it), and a ticker change continues "
             "it when it is a rename of one security: the same ISIN where "
             "both symbols carry one, else a change into a symbol with no "
             "position (a change into shares already held is a merger). So a "
             "country an ISIN gave in one account applies to the same "
             "security in the accounts whose exports carry none (`learned`, "
             "with the account it came from), worked out from the books on "
             "each run and never saved; a T1135 line on any symbol of a "
             "renamed security decides it before and after the change (a "
             "symbol's own line first, then the nearest earlier symbol's, "
             "then the nearest later one's) and outranks tobase.map's issuer "
             "country on every symbol of it; and neither crosses to a merger "
             "partner's position, or to a ticker bought again after it was "
             "sold or renamed away: that is another security, needing its "
             "own ISIN or line. A holding is over when the taxable accounts' "
             "pooled quantity, the gains engine's own, is flat and no "
             "registered account, each counted on its own, holds it; a "
             "registered account alone carries no holding over to the "
             "taxable accounts (its books may lack a split or its later "
             "exports), so shares the taxable accounts buy after their pool "
             "was flat are a new holding, and the registered account's ISIN "
             "from before is another holding's. A "
             "country is not learned across such "
             "a break, and the other holding's ISIN is not thrown away "
             "either: where another holding of the ticker, in any account "
             "and year, carried an ISIN that says otherwise on being foreign "
             "property, the security stays as decided and the threshold test "
             "is worked out the other way too, the verdict standing only "
             "when both readings agree (NOT RESOLVED otherwise, with the "
             "T1135 lines that settle it); where it only names another "
             "foreign country, the security is named for review with both "
             "lines, the total being the same. An ISIN is read for the report's "
             "year: the rows of that year; with none, the last before it "
             "and the first after, which must agree.", cont=True),
        Rule(R.CA_RPT_22,
             "A listed option keeps its own listing's country (CA-RPT-17 for "
             "a pooled Canadian issuer's). Where that and its share's decided "
             "classification disagree on being foreign property (a US-listed "
             "option on a share an ISIN makes Canadian, a Montreal-listed "
             "one on a foreign issuer's share) and no T1135 line names the "
             "contract, the threshold test is worked out with the option "
             "counted each way: the verdict stands only when both readings "
             "agree, and is otherwise NOT RESOLVED, with the T1135 lines on "
             "the option that settle it. The options of a share whose own "
             "country is open are counted each way with it.", cont=True),
    ]


def _canada(s: Dict[str, Any]) -> List[RuleSection]:
    c = _C.CANADA
    basis = _C.resolve_tax_date(c, s.tax_date)
    kw = _options(c, s)
    timing = kw["option_premium_timing"]
    start = kw["option_grant_since"]
    since_set = s.option_grant_timing_since not in (None, "")
    fut = _C.futures_settle_mode(s)
    froc = _C.foreign_roc_mode(s.replace(country=c))
    buyback = kw["option_buyback_loss_superficial"]
    xfer_acq = _transfers_as_acquisitions(s)

    if basis == "settle":
        year_rule = Rule(
            R.CA_DATE_01,
            "A trade belongs to the year it SETTLES (tax_date = "
            "\"settle\", CRA practice): a sale on Dec 31 that settles "
            "Jan 2 is next year's disposition.", keys=("tax_date",))
    else:
        year_rule = Rule(
            R.CA_DATE_02,
            "A trade belongs to the year it is TRADED (tax_date = "
            "\"trade\"; CRA practice is the settlement date).",
            keys=("tax_date",))
    tk = ("option_premium_timing", "option_grant_timing_since", "year")
    if timing == "grant":
        prem = [
            Rule(R.CA_OPT_01,
                 "Writing an option: the premium is a capital gain in the "
                 "year it is written (ITA s.49(1); option_premium_timing = "
                 "\"grant\")"
                 + (f", for contracts written from {start}" if start else "")
                 + (" (option_grant_timing_since" if since_set else
                    " (defaults to the project year; set "
                    "option_grant_timing_since once — `tjs new-year` "
                    "writes the previous year's default into the new "
                    "project") + ").", keys=tk),
            Rule(R.CA_OPT_02, "Earlier contracts keep close timing.",
                 keys=tk, cont=True),
            Rule(R.CA_OPT_11,
                 "Such a transition contract closed in the project year "
                 "(bought back, expired or cash-settled) has its premium "
                 "taxed in this year, which is right only if its write "
                 "year's return did not report it: with no filed-year "
                 "lock recording how that year was filed, `tjs run` "
                 "warns with the premium at stake, `tjs "
                 "option-boundary` asks, and the checklist's "
                 "option-boundary step needs attention until "
                 "option_grant_timing_since is lowered to the write year "
                 "(the premium then stays there) or the step is marked "
                 "done (`tjs checklist --done option-boundary`: the "
                 "transition is right).", keys=tk),
            Rule(R.CA_OPT_03,
                 "Buying it back: the cost is a capital loss in the "
                 "buy-back year. Expiry adds nothing.", keys=tk),
            Rule(R.CA_OPT_04,
                 "A bought option's cost is a loss on its expiry date.",
                 cont=True),
        ]
    else:
        prem = [
            Rule(R.CA_OPT_05,
                 "Writing an option: nothing is taxed until it closes "
                 "(option_premium_timing = \"close\").", keys=tk),
            Rule(R.CA_OPT_10,
                 "Buying it back or expiry: the premium minus the cost is "
                 "a gain or loss on that date.", keys=tk),
            Rule(R.CA_OPT_04,
                 "A bought option's cost is a loss on its expiry date.",
                 cont=True),
        ]
    return [
        ("Tax year and dates", [
            year_rule,
            Rule(R.CA_DATE_03,
                 "Settle dates come from the broker when printed (one "
                 "earlier than the trade date is refused; one more than 7 "
                 "days after it is booked as printed and flagged)."),
            Rule(R.CA_DATE_04,
                 "Otherwise: T+1 (from 2024-05-27 in CAD and MXN, "
                 "2024-05-28 in USD), T+2 from 2017-09-05, T+3 before "
                 "(T+5 before 1995-06-07 in USD and CAD); "
                 "other markets T+2 — from 2014-10-06 in the UK, the EU "
                 "and Switzerland (T+1 from 2027-10-11 in every EU "
                 "currency, sterling and the Swiss franc), 2016-03-07 in "
                 "Australia and New Zealand, 2018-12-10 in Singapore and "
                 "2019-07-16 in Japan (T+3 before each), always in Hong "
                 "Kong, and on the North-American dates elsewhere; "
                 "options T+1, but an exercise or assignment takes its "
                 "stock leg's date.", cont=True),
            Rule(R.CA_DATE_05,
                 "Days skip weekends and settlement holidays (US: NYSE and "
                 "Federal Reserve holidays; Canada: TSX holidays, "
                 "Remembrance Day, Truth and Reconciliation; elsewhere "
                 "weekends only). The cycle and calendar are the listing's "
                 "market, not the quote or settlement currency's, in every "
                 "parser (IB, Questrade, RBC and the generic importer, "
                 "one rule): a US-dollar unit listed on the TSX "
                 "(SAMPLF.U.TO) settles on the Canadian cycle and "
                 "calendar, a US stock settled in Canadian dollars on the "
                 "US one, and a US-dollar line listed on the LSE (.L) or "
                 "the ASX (.AX) on that market's cycle. A trade in US "
                 "dollars on a Canadian market also skips the US "
                 "settlement holidays (CDS settles US dollars only when "
                 "US clearing does: a TSX US-dollar unit bought the day "
                 "before Juneteenth settles the day after it); the trade "
                 "currency is the row's.", cont=True),
            Rule(R.CA_DATE_06,
                 "The generic importer uses a mapped settle column (one "
                 "more than 31 days after the trade is refused, more than "
                 "7 is flagged), else this cycle (settle_on_trade_date = "
                 "true keeps the trade date); its futures and its $0 "
                 "option closes on the expiry day follow the two rules "
                 "below. An IB trade row's own settle date (a Flex "
                 "query's Settle Date Target) is its settle date (one "
                 "before the trade or more than 31 days after it is "
                 "refused); this cycle is the fallback when the "
                 "statement gives none, and IB futures and expiries "
                 "follow the rules below.", cont=True),
            Rule(R.CA_DATE_07, "Crypto settles on the trade date;",
                 cont=True),
            Rule(R.CA_DATE_08,
                 "an option expiry is dated its expiry day, and so is a "
                 "right or warrant expiry (the date in the row's "
                 "description, \"AS OF\" or \"EXP\", when it is at most "
                 "7 days before the posting date; else the posting "
                 "date), settled the same day.", cont=True),
            Rule(R.CA_DATE_15,
                 "An expiry the broker posts later (Questrade and RBC post "
                 "it the next business day) is moved back to the "
                 "contract's expiry date when posted at most 7 days after "
                 "it; one posted later keeps its posting date.",
                 cont=True),
            Rule(R.CA_DATE_16,
                 "A trade in the same contract on its expiry day settles "
                 "no later than the expiry, even when the broker prints a "
                 "later settle date.", cont=True),
            Rule(R.CA_DATE_17,
                 "Webull prints the SETTLE date: it is the row's settle "
                 "date and the trade date is walked back one settlement "
                 "cycle over business days (a sale printed Jan 2 traded "
                 "Dec 31); an option expiry row's date is the expiry "
                 "itself.", cont=True),
            (Rule(R.CA_DATE_09,
                  "Futures and futures options settle on the TRADE date "
                  "(futures_settle = \"trade\": variation margin settles "
                  "the P/L daily).", keys=("futures_settle",))
             if fut == "trade" else
             Rule(R.CA_DATE_10,
                  "Futures and futures options settle on the next "
                  "settlement day (futures_settle = \"next_day\").",
                  keys=("futures_settle",))),
            Rule(R.CA_DATE_SESSION,
                 "A trade is dated by its exchange's trade date, not the "
                 "broker's clock: IB stamps US Eastern time, so a US stock "
                 "or ETF filled in the overnight session (20:00 ET or "
                 "later, Sunday to Thursday nights, and its after-midnight "
                 "part on a day the NYSE is closed) trades on the NEXT "
                 "trading day and settles from it (a Dec 30 20:30 fill "
                 "trades Dec 31 and settles in January). So does a "
                 "futures or futures-option fill in its venue's evening "
                 "session or on a weekday the exchange is closed: a "
                 "CME contract in any currency, or a US-dollar contract "
                 "on a venue with no session data, in the CME evening "
                 "session (18:00 ET "
                 "or later, Sunday to Thursday), a Montreal Exchange one "
                 "from 20:00 ET (any evening, Canadian trading days), and "
                 "from May 29, 2026 (17:00 ET) a CME fill after the 17:00 "
                 "ET close, on a Saturday or on a Sunday (the 24/7 crypto "
                 "contracts' weekend session); and a US-dollar "
                 "option filled in Cboe Global Trading Hours (20:15 ET or "
                 "later, Sunday to Thursday, or on a weekday the exchange "
                 "is closed: the holiday session) on a root with that "
                 "session: "
                 + ", ".join(sorted(_evening_roots())) + " (market data "
                 "shipped in taxjson/data/markets.toml, extended or "
                 "overridden by ticker.map `EVENING ROOT [NO]` lines; the "
                 "run notes once per root when the built-in list moved a "
                 "fill). A fill on the ASX, HKEX, "
                 "Tokyo, Singapore or NZX exchanges (an AUD, HKD, JPY, SGD "
                 "or NZD row, any asset class, but for a future on a venue "
                 "named above) is dated and timed in the "
                 "exchange's local time. Every other fill keeps the clock "
                 "date. A "
                 "moved fill sorts before that day's other trades; the "
                 "broker's stamp is kept (broker_time)."),
            Rule(R.CA_DATE_14,
                 "Rows at the same date and time keep the export's row order (Webull "
                 "prints no clock time, nor does the generic importer unless its "
                 "date format has one; Questrade stamps midnight): a write listed "
                 "before its same-day buy-back is a write and a buy-back, and a sale "
                 "listed before a same-day rebuy is made from the shares held before "
                 "it. A Questrade file written by `tjs fetch` (the taxjson-fetch "
                 "plugin) keeps the API's row order within a day, and a re-fetch "
                 "merge keeps it too. A newest-first export is read bottom-up (each "
                 "of one account's downloads pasted into one file in its own "
                 "direction); rows of different accounts at one moment follow the "
                 "accounts' names in alphabetical order (not their order in "
                 "taxjson.toml, which reordering the file would change), in the run "
                 "and in every recompute of the blended book (check-filed, audit, "
                 "t1135, carryover, wash-sales --explain). Rows that settle on the "
                 "same day but traded on different days (a Friday trade and the next "
                 "trading day's trade both settling after a settlement holiday) go "
                 "in TRADE order, the earlier trade date first. Fixed places at one "
                 "moment: an opening balance first, then a split (effective at the "
                 "open), an assignment's option leg before its stock leg, then the "
                 "trades; cost adjustments last. A cost adjustment read from an "
                 "export (a return of capital, the generic importer's adjust row) is "
                 "stamped 09:30:00 by every importer, whatever clock its row carries "
                 "(the broker's posting): on its day it follows the rows stamped "
                 "09:30:00 or earlier (every trade of an export with no clock) and "
                 "precedes those clocked later; a trade stands at its settlement "
                 "date, so one settling after the adjustment's day follows it. The "
                 "generic importer's other rows keep its date format's time (an "
                 "opening row: 00:00:00); a .tt ADJUST line the time written on it." + _UNTIMED_ORDER),
            Rule(R.CA_DATE_18,
                 _DOWNLOADS_ORDER + "; give such rows distinct times or put "
                 "them in one file.", cont=True),
            Rule(R.CA_DATE_11,
                 "Interest and other income belong to the year they are "
                 "PAID."),
            Rule(R.CA_INC_DATE_DIV,
                 "A corporation's dividend, Canadian or foreign, belongs "
                 "to the year it is PAID (s.82(1)), not the record or "
                 "ex-dividend date."),
            Rule(R.CA_INC_DATE_PIL,
                 "A payment in lieu of a dividend belongs to the year it "
                 "is paid."),
            Rule(R.CA_INC_DATE_ROC,
                 "A corporation's return of capital (s.53(2)(a)) and a "
                 "foreign issuer's lower the ACB on the date they are "
                 "PAID."),
            Rule(R.CA_INC_DATE_ROC_TRUST,
                 "A Canadian trust's return of capital (T3 box 42) lowers "
                 "the ACB when it becomes PAYABLE (s.53(2)(h)): on the "
                 "record date the export prints (Questrade and RBC \"REC "
                 "mm/dd/yy\"), so a sale between the record date and a "
                 "January pay date is on the reduced ACB. IB prints no "
                 "record date: the pay date is used, and a January-paid "
                 "one is warned about (check the prior year's T3 box 42 "
                 "and move it to Dec 31 with a .tt ADJUST pair; the "
                 "warning stops once that pair is in the books). A "
                 "hand-entered ADJUST with a record date is dated the "
                 "same way, with or without `type=roc`. Every "
                 "engine pass dates it the same way (run, audit, "
                 "explain). When the record date falls in the "
                 "year before the pay date, the pay-year run names, as "
                 "ATTENTION, each sale of that earlier year whose ACB it "
                 "lowers (that year may be filed without it).",
                 keys=("corporate_distributions",)),
            Rule(R.CA_INC_DATE_TRUST,
                 "A Canadian trust's distribution belongs to the year it "
                 "became PAYABLE (s.104(13)): a row the broker calls a "
                 "distribution (\"DIST ON\", RBC \"Distribution\") on a "
                 "Canadian issuer (its ISIN country when the export gives "
                 "one, else a Canadian listing) is "
                 "dated by its printed record date — in divs-sum, the "
                 ".sum, the estimate, instalments and the divs / roc / "
                 "events views' windows (each row still shows its pay "
                 "date). Split-share "
                 "corporations say \"Distribution\" too but are "
                 "corporations (paid date): the split-share list — "
                 + ", ".join(sorted(_split_share_roots())) + " (market "
                 "data shipped in taxjson/data/markets.toml, extended or "
                 "overridden by ticker.map `SPLITSHARE ROOT [NO]` lines; "
                 "the run notes once per issuer when the built-in list "
                 "decided) — any row "
                 "whose description says \"SPLIT CORP\", and the "
                 "issuers in corporate_distributions"
                 + (f" ({', '.join(_corp_list(s))})" if _corp_list(s)
                    else "") + " — every class and series of each root. "
                 "A record date 92 days or more before the pay date (or "
                 "after it) is not used: the pay date is, with an "
                 "ATTENTION line. A distribution its record date moves "
                 "into another year than its pay date is listed on the "
                 "console (ATTENTION): one of the two project years "
                 "leaves it out. The tax withheld on a payment is dated "
                 "with it. A foreign fund keeps the pay date, and so does an IB "
                 "row: IB prints no record date and calls a trust's "
                 "distribution a dividend, so a trust cannot be told from "
                 "a corporation (the ex date IB's accruals give is not "
                 "used). The T3 slip is authoritative.",
                 keys=("corporate_distributions",)),
            Rule(R.CA_INC_DATE_ISSUER,
                 "The exports do not say which Canadian issuer is a "
                 "trust: for the two record-date rules above every "
                 "Canadian issuer is a trust except the split-share "
                 "corporations and the issuers in corporate_distributions. "
                 "So a corporation's return of capital with a printed "
                 "record date is dated by it until its issuer is listed "
                 "there (when that date crosses a year, the ATTENTION "
                 "line points out a description naming a Corp, Inc or "
                 "Ltd), and the January return-of-capital warning asks "
                 "whether the issuer is a trust rather than assuming it.",
                 keys=("corporate_distributions",)),
            Rule(R.CA_DATE_12, _tz_rule_text(s),
                 keys=("local_timezone",)),
            Rule(R.CA_DATE_13, _TT_DATES),
        ]),
        ("Currency", [
            Rule(R.CA_FX_01,
                 "Every amount is converted to CAD at the Bank of Canada "
                 "rate for its date (the settle date for trades; income, "
                 "withholding and fees the day they are paid);",
                 keys=("base_currency",)),
            Rule(R.CA_FX_03,
                 "the daily average from 2017-03-01, the noon rate before "
                 "(from 2007-05-01); Yahoo only before May 2007, for a "
                 "currency the Bank does not publish, or a series it "
                 "stopped. A noon rate the run could not get (the download "
                 "failed, or offline with none in the cache) is stood in for "
                 "by another source's: the run names the rows' dates and "
                 "currency, and the books of the tax year their figures land "
                 "in and later are not clean, the filing commands refusing "
                 "them, until a run gets the noon rate (a foreign-cash line "
                 "at such a rate is not named).", cont=True),
            Rule(R.CA_FX_02,
                 "The rates file carries each rate over weekends and holidays for up to 7 days, "
                 "and a day with no row there uses the latest row of the 5 days before, so a rate "
                 "up to 12 days old is used (real Bank of Canada gaps are 4 days or less). A row "
                 "dated after the Bank's last published rate (today until it publishes, a trade "
                 "settling after today) takes that rate, the books not clean until a run's rates "
                 "hold its day's: of the filed year or an earlier one, the filing commands refuse "
                 "it, and `tjs sum` and `tjs estimate` answer it with a warning while the year "
                 "runs and refuse it once the year has ended; a later year's row is only said, "
                 "and a sheltered account's is said aside. `tjs run` asks at most once an hour "
                 "while the file lacks the rate of the last day the books need (the year's last "
                 "day, or today while the year runs). A row with no rate after that, or a "
                 "currency with no rates at all, stops the run naming the row's date and currency "
                 "pair — taxjson carries no built-in rate (the stand-alone converters accept your "
                 "own rate with --default-rate). `tjs fx-cash` counts a cash event with no rate "
                 "row in those 5 days as unrated, `tjs crypto-sends` leaves a send (and a "
                 "stablecoin pool row) with none unpriced; `tjs div-estimate`, `tjs stress` and "
                 "`tjs harvest` estimate at the newest rate.", cont=True),
            Rule(R.CA_FX_04,
                 "A futures contract is booked on its settled P/L: nothing is paid to open "
                 "one, so its notional is never converted. Each close's P/L (commissions "
                 "included, average cost of the open contracts; a negative price keeps its "
                 "sign) is converted at that closing leg's rate. The average is taken over the "
                 "open contracts of the same direction in ALL your taxable accounts (s.47), so "
                 "which of them holds a contract does not change the gain; a fill closes only "
                 "its own account's position, and a long in one account and a short in another "
                 "are two positions, each realized in the year its account closes it;"),
            Rule(R.CA_FX_05,
                 "Schedule 3 shows a gain as proceeds and a loss as ACB.",
                 cont=True),
            Rule(R.CA_FX_06, "Options on futures are ordinary options.",
                 cont=True),
            Rule(R.CA_FX_07,
                 "Gains on holding foreign cash (s.39(1.1)) are NOT in the "
                 "Schedule 3 totals; `tjs fx-cash` applies one method: "
                 "every spend of a foreign currency is a disposition, with "
                 "one pooled average cost per currency across the taxable "
                 "accounts; a conversion is at the Canadian-dollar amount "
                 "actually paid or received, its commission included; a "
                 "move between two of your "
                 "own accounts in the books is not a disposition (the "
                 "units and their cost stay in the one pool while in "
                 "transit, so how long a move takes changes nothing — "
                 "one still in transit at the year end is carried into "
                 "the next year by the close — nor "
                 "an arrival the receiving broker books up to 7 days "
                 "before the other one books the departure); "
                 "money from outside the "
                 "books costs what you declare (the day's rate only when "
                 "you opt in with `spot`; it joins the pool at that cost "
                 "before it repays a debt of the account it comes into), "
                 "and money leaving them is "
                 "declared too (kept elsewhere: it leaves at its cost; "
                 "converted or spent: a disposition); a negative balance "
                 "in a broker account is a debt in that currency, and "
                 "repaying it realises the move since it was borrowed "
                 "(s.39(2)); repaid with currency you held, that "
                 "currency is disposed of at the day's value and the "
                 "debt settled at it, each realising its own gain or "
                 "loss. Of the year's net gain or net loss on disposing "
                 "of currency (s.39(1.1)), only the part beyond the $200 "
                 "annual exemption counts (within $200 it is nil); a "
                 "gain or loss on repaying a debt counts in full. Cash "
                 "moves on a trade for cash, income, withholding, fees, "
                 "a return of capital a broker paid in cash "
                 "and the cash a corporate action pays (cash in lieu of a "
                 "fraction, whether booked as its own sale or inside an "
                 "exchange's proceeds, and boot); a share-for-share "
                 "exchange, a coin-for-coin swap, a fee paid in a coin, "
                 "a reward in a coin, securities moved in kind (into "
                 "or out of a registered plan, or arriving at the "
                 "broker's book value) and an opening balance (a "
                 "position already held on its snapshot day) move none. "
                 "A conversion's commission in the currency it sells is "
                 "part of the units disposed of, and one in the currency "
                 "it buys comes off the units bought. A USD stablecoin is "
                 "US-dollar cash (CA-CRYPTO-02; the report says so): a "
                 "reward paid in one brings those US dollars in, at the "
                 "value its income is booked at when that is in Canadian "
                 "dollars (else at the day's rate). The "
                 "default ledger reads only the trades and income — no "
                 "conversion, deposit, withdrawal, margin balance or "
                 "opening pool — so its figure is NOT RELIABLE and is "
                 "never shown as reportable. The opt-in ledger v2 "
                 "(fx_cash_ledger = \"v2\", under audit) reads them, "
                 "reconciles each broker account to its statement "
                 "balances, opens the year with the pool the prior year "
                 "closed with (or CASHOPEN lines), and computes nothing — "
                 "listing why — on a missing opening pool, an undeclared "
                 "move, a reconciliation gap or an overdraft in an "
                 "account that does not reconcile. It reads the exports "
                 "of IB, RBC, Questrade, Kraken and Coinbase; an account "
                 "of a broker whose export it does not read (Webull, the "
                 "generic importer) that moves foreign cash is refused "
                 "until its .tt cash lines are declared complete "
                 "(`CASHBOOK <book> complete`), and the report lists "
                 "those accounts.",
                 keys=("fx_cash_gains", "fx_cash_ledger",
                       "fx_cash_inflow_cost")),
        ]),
        ("Cost base (ACB)", [
            Rule(R.CA_ACB_01,
                 "Average cost (s.47): one pool per identical property "
                 "across all your taxable accounts."),
            Rule(R.CA_ACB_02,
                 "Purchase commissions add to the ACB; sale commissions "
                 "are outlays.", cont=True),
            Rule(R.CA_ACB_COMMREFUND,
                 "A commission refunded later ("
                 + _COMMREFUND_ROWS + ") is netted against that "
                 "trade's commission: a lower ACB for a purchase, a "
                 "smaller outlay for a sale. The trade may be in another "
                 "statement of the account (a December trade refunded in "
                 "January); a refund naming one execution of an order "
                 "nets against that order."
                 + _COMMREFUND_NO_TRADE, cont=True),
            Rule(R.CA_ACB_03,
                 "The single pool needs a full `tjs run` (not "
                 "`--account`, and no elections pending).", cont=True),
            Rule(R.CA_ACB_04,
                 "Identical property is the same symbol with its listing "
                 "suffix (.TO, .US). A Canadian listing is one symbol "
                 "whatever venue the input names: ROOT.TO, with a TSX "
                 "preferred series dotted (FTN.PR.A.TO) — .V (on a CAD "
                 "row), .VN, .CN and .NE fold into .TO for broker exports "
                 "and .tt lines alike. Two other listings are one "
                 "security only when ticker.map joins them. Renames and "
                 "splits carry the pool forward (CA-ACB-RENAME)."),
            Rule(R.CA_ACB_CODES,
                 "A broker's internal security code (Questrade writes "
                 "one letter + digits, e.g. X000123, on rows of shares "
                 "transferred in) is the line a currency-journal leg "
                 "of the same description in the same account and "
                 "currency names (Questrade's BRW \"... JOURNAL "
                 "POSITION FROM CAD\": the security's US-dollar line); "
                 "else the security the account's own "
                 "trades of the same description name (a spinoff or "
                 "rights leg read by its own name, never its parent's; "
                 "one listing only); else the security "
                 "of the transfer it arrived by (an outgoing transfer of "
                 "the same quantity in another export of the project, up "
                 "to 10 days before the arrival and 3 after, whose "
                 "security name agrees — one candidate only, and none "
                 "naming another share of the company); else, for a "
                 "code with no transfer-in, the one listing in the "
                 "project's books whose name is EQUAL to it, or the one "
                 "listing of the same broker's descriptions of which its "
                 "description is a cut-off prefix (the description is "
                 "exactly the export's width, three strong words "
                 "before the cut, no designator cut off). Names are "
                 "compared once case, punctuation, generic share words, "
                 "corporate-form words (INC, CORP, LTD), common "
                 "abbreviations (RES = RESOURCES, MFG, HLDGS, N V = NV, "
                 "& = AND) and broker boilerplate (REPSTG ..., TRANSFER "
                 "IN ..., a broker's name, IB's /domicile) are set aside. "
                 "The share designators always count: the class letter, "
                 "voting / subordinate / multiple voting, ADR vs "
                 "ordinary, preferred, units, warrants, rights, NEW — "
                 "class A is never booked as class C; only a transfer "
                 "that pairs by quantity and date with no other leg in "
                 "the window tolerates a class letter or ORDINARY / ADR "
                 "stated by ONE broker only, and not when a designator "
                 "was cut off with the boilerplate. A code's "
                 "kind and class are read over ALL of its descriptions "
                 "(a spinoff or rights leg by its own name only, never "
                 "its parent's class letter) and a listing's over all "
                 "its names: a code any row of which states a warrant, "
                 "right, preferred share or class letter is never booked "
                 "as a listing whose name states none or another, and a "
                 "code that states none never as a listing that does "
                 "(one plain-worded row of a warrant code does not make "
                 "it the common). UNITS is no kind of security in that "
                 "reading over all descriptions: a trust, REIT, fund, "
                 "ETF or LP is worded \"TRUST UNITS\" / \"UNITS DIST ON "
                 "...\" on some rows only; a SPAC unit is told apart by "
                 "its bundle wording (its warrant word, its class "
                 "letter), never by the word UNIT. Every row of a "
                 "code, and the spinoff / rights chain Questrade books "
                 "under it, is booked under the one listing it resolves "
                 "to. Questrade's event "
                 "wording (CASH DIV ON ..., COMMON STOCK ...) is cut "
                 "from its own descriptions only, a designator after "
                 "COMMON STOCK kept. "
                 "Inferred codes are listed in "
                 "one note per account and by `tjs transfers`; any "
                 "ticker.map rule naming the code (a rename, DELETE, "
                 "DISTINCT, a dated RENAME) wins and is recorded as such; "
                 "a code nothing identifies stays a security of its own "
                 "(ATTENTION, once per code, naming a near match and the "
                 "GLOBAL line to add if it is right). Identification "
                 "only: no tax rule changes.", cont=True),
            Rule(R.CA_ACB_RENAME,
                 "A ticker change is a dated event in the books (a broker "
                 "corporate-action row; a .tt line `RENAME YYYY-MM-DD OLD "
                 "NEW` in any account's .tt file, which applies to every "
                 "account of the same kind (securities or crypto, "
                 "CA-CRYPTO-RENAME) whose books hold OLD before the date (units a `.tt` `OPENING "
                 "... cost=unknown` line opens on or before the date are held: they carry to NEW at "
                 "their unknown cost) and is recorded once; a "
                 ".tt SPLIT line; or, legacy, a ticker.map line `RENAME "
                 "OLD NEW YYYY-MM-DD`, still read): on that date the pool, "
                 "its ACB and acquisition dates carry from OLD to NEW (into a NEW already held, the "
                 "merged pool shows the later of the two last purchases and of the two opening lots' "
                 "dates, as one symbol bought twice does: the date the days held, Schedule 3's year "
                 "of acquisition and the planning views' 30-day window count from; only a side never "
                 "bought gives way to the other, and one bought and sold out keeps its purchase, as "
                 "one symbol does), and the "
                 "superficial-loss rule treats OLD before the date and NEW after it as "
                 "identical property for a pure ticker change. An elected share exchange acquires distinct received property (CA-SL-07). For a pure rename, NEW's own trades before the date are another "
                 "security (an existing independent NEW position), except within a week "
                 "before it (a broker booking the new ticker early). A trade in OLD "
                 "after the date is a different security unless the declaration says "
                 "it is the renamed shares (`late=fold`, booked as NEW); `late=separate` records another company reusing the ticker. Such trades are listed by `tjs renames` and stop `run --strict` until "
                 "declared (a short one makes is no purchase missing from the files: `find-missing-history` "
                 "names the declaration as its fix, and `--write-missing-history` "
                 "writes no opening for it); a line's "
                 "late= applies to its own account's late rows and to "
                 "every account without a line of its own that held OLD "
                 "before the date (another account's line may choose "
                 "otherwise for its rows); an account that did not hold "
                 "OLD keeps its OLD rows as OLD, listed as undeclared, "
                 "unless its own line says late=fold. An account's late "
                 "rows are the ones the engine takes after its own "
                 "rename row: the engine orders by settlement date and "
                 "takes a ticker change ahead of every trade executed on "
                 "its date, so an OLD trade executed that day is late "
                 "even at an earlier clock time than an evening "
                 "corporate-action row; an OLD row it books on an "
                 "earlier date than its broker's rename row is still "
                 "OLD. "
                 "Every declaration of one change is one event, dated "
                 "the earliest declared; the changes apply in date "
                 "order, so a ticker changed twice (A to B, then B to "
                 "C) carries the position both times, on one date too "
                 "(any rename row into B on the date, the broker's "
                 "included, counts as holding B). Where B to C is applied before A to B on one date and an account held B from more than a week before it, they are two companies: B is A's shares from "
                 "that date. Where the rows leave open one company or two (B not so held, B to C second, an election, a split of B or an option on one that day), they are read as one and a loss that turns on it is named. A declaration naming "
                 "the symbol ticker.map gives OLD (GLOBAL RAW OLD) books "
                 "on the RAW rows too. "
                 "A declaration no account's books carry (no account of "
                 "its kind holds OLD before the date: a typo of the "
                 "symbol, a late date) books nothing: a Warning names "
                 "the line, `tjs renames` lists it and `run "
                 "--strict` stops. "
                 "Declarations that cannot all be true stop the "
                 "run naming the lines: OLD renamed to two symbols, one "
                 "change on two dates more than a week apart, a cycle "
                 "(A to B and B to A), one account choosing both "
                 "late=fold and late=separate." + _RENAME_ROWS + " An undated "
                 "rename (GLOBAL, or RENAME without a date) applies to "
                 "every row of OLD. "
                 "IB's temporary symbol (a time stamp YYYYMMDDHHMMSS before "
                 "the ticker, given around a corporate action) listed "
                 "under the ticker's own contract id is that ticker: "
                 "its rows are booked as the ticker, no ticker.map line "
                 "needed (a ticker.map line naming the stamped symbol, in "
                 "any keyword, wins: it keeps its rows); a ticker change "
                 "IB shows only as one contract id under two symbols is "
                 "booked as this dated event (OLD the symbol whose trades "
                 "end first, the date 00:00 on NEW's earliest row of any "
                 "section — a trade, a transfer, a corporate action, a "
                 "dividend, a return of capital; the dates "
                 "are that contract id's own, read from every IB account "
                 "of the project: one decision and one date in every "
                 "account — a ticker another company "
                 "used has its own id), never toward a "
                 "temporary symbol or IB's `.OLD` placeholder, with a "
                 "Warning naming the way out "
                 "(ticker.map `DISTINCT OLD NEW`: two securities; a .tt "
                 "`RENAME ... late=separate`), only when the rows date it: "
                 "OLD's last row that moves a position or its cost (a "
                 "trade, a transfer, a corporate action, a return of "
                 "capital — not a dividend, withholding or payment in "
                 "lieu, which stay OLD's income) on an earlier day than "
                 "NEW's earliest row. Otherwise — NEW's rows begin on or "
                 "before that row, a symbol is listed under several "
                 "contract ids in one statement — nothing is booked and "
                 "an ATTENTION line gives the .tt line `RENAME <date> OLD "
                 "NEW` (NEW's earliest row in any account) and why. "
                 "Nothing is booked from the contract id when the "
                 "account's rows book the change (a split that changes "
                 "the symbol, a merger the corporate-action stage books, "
                 "a .tt SPLIT row moving OLD to NEW); a corporate action "
                 "that names both but books nothing (a CUSIP/ISIN change "
                 "row) leaves the contract id's verdict in force. Nor "
                 "when a declaration renames OLD to another symbol (it "
                 "decides; ATTENTION); a .tt RENAME line or a ticker.map "
                 "rule joining the two in the rows' direction books it "
                 "instead — one dated after an IB account's first NEW "
                 "trade or transfer stops the run naming that account "
                 "and day, and one declaring NEW to OLD while the rows "
                 "date OLD to NEW is an ATTENTION line. A "
                 "weaker look-alike (Questrade, RBC, Webull: two symbols "
                 "sharing a description, the new one going short) is only "
                 "suggested, as the .tt line. A RENAME naming an option "
                 "contract or a future is refused: a contract never "
                 "becomes shares (or shares a contract) by a ticker "
                 "change, an option follows its underlying's change (the "
                 "stock's line is the one to write), and another expiry, "
                 "strike or right is another contract. A RENAME between "
                 "two spellings of one listing in the books (a Canadian "
                 "venue folds into .TO: A.TO and A.CN) books nothing, "
                 "said as an Info line. A legacy ticker.map dated RENAME "
                 "naming an option or a future is refused the same "
                 "way, and so is an undated ticker.map line (GLOBAL, "
                 "TOBASE, JOURNAL, RENAME without a date) joining an "
                 "option or a future with shares, an option with a "
                 "future, or two option contracts of another expiry, "
                 "right, strike or market; a respelling of one contract "
                 "(the same expiry, right, strike and market) may be "
                 "joined." + _RENAME_OPTIONS, cont=True),
            Rule(R.CA_ACB_05,
                 "Accounts typed \"sheltered\" (RRSP, TFSA, FHSA, LIRA, "
                 "RESP...) are tracked but kept out of the filing totals. "
                 "For the superficial-loss rule they count as affiliated "
                 "holders."),
            Rule(R.CA_STKDIV_01,
                 "A stock dividend's new shares enter the pool at $0 cost. "
                 "Its declared amount (a dividend, and by law also the new "
                 "shares' cost) is not in the broker's export: add it "
                 "([[distributions]] in taxjson.toml or a .tt ADJUST) — "
                 "that books the ACB only; the dividend itself is reported from the T5/T3 "
                 "slip (taxjson does not count it as income). A taxable "
                 "run of the dividend's year says so until the cost is in "
                 "the books. The new shares are "
                 "an acquisition for the superficial-loss rule. Shares of "
                 "ANOTHER security (another class) paid as a stock "
                 "dividend are not booked: the parse says UNBOOKED; enter "
                 "them by hand."),
            Rule(R.CA_STKDIV_02, _CA_STKDIV_SHORT, cont=True),
            Rule(R.CA_DIST_01,
                 "[[distributions]] (taxjson.toml): a non-cash distribution "
                 "(a reinvested capital-gains distribution, a late return-of-capital "
                 "factor) becomes an ACB adjustment sized on the shares "
                 "held on its record date — the settled position, each "
                 "ticker's own shares — and booked on those shares only "
                 "(a trade straddling the record date is not the "
                 "holder's). The per-share amount is in the project's "
                 "base currency (a US-listed fund's USD factor is "
                 "converted by the user first). Its "
                 "income is on the T3/T5 slip; taxjson does not count "
                 "it. A return-of-capital row warns when the book already "
                 "has that ROC or still counts its cash as a dividend."),
            Rule(R.CA_DIST_02,
                 "An RBC \"NOTIONAL DISTRIBUTION ADJUSTMENT TO BOOK COST\" "
                 "row raises the ACB by its amount (a reinvested "
                 "distribution); the distribution itself is income on the "
                 "fund's T3 (usually box 21) and is NOT counted — the "
                 "parse warns: take it from the slip."),
            Rule(R.CA_DIST_03,
                 "A reinvested cash distribution (DRIP: Questrade REI, RBC "
                 "REI or \"Reinvest @\") is the income row plus a purchase "
                 "of the new units at the amount reinvested — their cost, "
                 "and an acquisition for the superficial-loss rule."),
            Rule(R.CA_ACB_06, "Return of capital lowers the ACB "
                 "(`roc-sum` totals it against T3 box 42)."),
            Rule(R.CA_ACB_07,
                 "Received with no shares held, or beyond the ACB, it is a "
                 "capital gain and the ACB is nil (s.40(3)); Schedule 3 "
                 "shows that gain with no proceeds (13199 = 0, the gain on "
                 "13200).", cont=True),
            Rule(R.CA_ACB_13,
                 "A basis increase (a notional distribution) posted after "
                 "the position was fully sold has no shares to raise: it "
                 "goes into the next purchase's ACB (never a short's proceeds), "
                 "with a warning to re-date it before the sale."),
            Rule(R.CA_ACB_14,
                 "An ADJUST on a short position is the short seller's "
                 "compensation payment: it changes the cover's gain. So is an amount paid by "
                 "an account that is short and holds none of the shares, whatever another of "
                 "yours holds, and a part taken back; one taken back whole changes no gain.",
                 cont=True),
            (Rule(R.CA_ACB_08,
                  "For IB only, a foreign issuer's return of capital (by "
                  "ISIN) is a dividend (s.90(1); foreign_return_of_capital "
                  "= \"dividend\"). Other brokers always lower the ACB.",
                  keys=("foreign_return_of_capital",))
             if froc == "dividend" else
             Rule(R.CA_ACB_09,
                  "Return of capital lowers the ACB for every issuer "
                  "(foreign_return_of_capital = \"acb\").",
                  keys=("foreign_return_of_capital",))),
            Rule(R.CA_ACB_10,
                 "An unresolved transfer left in the taxable gains input "
                 "stops the run until its original purchase is declared (.tt ACQUIRED "
                 "line). Accepted own-account moves (CA-ACB-OWN-MOVE), "
                 "arrivals using stated book value (CA-ACB-TRANSFER-BV), "
                 "and transfers covered by declared history are handled "
                 "before this refusal."),
            Rule(R.CA_ACB_OWN_MOVE,
                 "A move of shares between two of your taxable accounts "
                 "(a transfer-out paired with a transfer-in as one move "
                 "of your own, CA-ACB-TRANSFER-BV), or of coins between "
                 "two of your taxable crypto accounts (a send paired with "
                 "its arrival by `tjs crypto-sends`), is not a "
                 "disposition "
                 "and not an acquisition: the ACB stays one pool "
                 "(CA-ACB-01), so no figure you file changes, and neither "
                 "leg is a purchase for the superficial-loss window. Each "
                 "account's books still carry it — the units leave the "
                 "sending account and join the receiving one at the start "
                 "of the earlier row's day — so `tjs list`, `sanity`, "
                 "`find-missing-history` and the checklist see the "
                 "receiving account hold them. In one account's own "
                 "baseline (<account>.sum) the units leave the sender at "
                 "its average cost with no sale, and the receiver's sales "
                 "of them have no cost there. What the pairing leaves of "
                 "a row stays a transfer in or out; a move to or from a "
                 "registered account is an in-kind move, never this. The position each account's broker marks are read against (CA-DISP-04) is the one it holds after the move: the sender's trades made by the move's date that settle after it are read before the move (a sale's close mark finds the shares it sold), and shares it bought by then are the move's, not the sender's again; a purchase traded after the move is the sender's own, even where the move took more than the files show it held."),
            Rule(R.CA_ACB_TRANSFER_BV,
                 "A broker's transfer rows in a taxable account are kept "
                 "out of the books. Shares that arrive from outside your "
                 "books (a transfer-in no transfer-out of yours cancels: "
                 "the same security after ticker.map and the listings "
                 "the run joins by their transfer journal, the same "
                 "quantity "
                 "and closest date first, within 10 days, across your "
                 "taxable accounts, or in one account another listing of "
                 "the same root — ZZQ.TO / ZZQ.US — within 3 days, a "
                 "listing journal, or 11 to 45 days before it a "
                 "transfer-out of the same security and quantity in "
                 "another of your taxable accounts when neither has "
                 "another candidate: a slower move of your own, said as "
                 "Info, the shares keeping their ACB; a transfer-out of "
                 "another security, a later one, one further away, or "
                 "one an in-kind move pairs with a registered account's "
                 "transfer-in (booked or not) cancels nothing, and an "
                 "earlier one nothing paired is named on the arrival's "
                 "ATTENTION line; a transfer-in an in-kind move pairs "
                 "with a registered account's transfer-out, booked or "
                 "not, is that move's, never such an arrival) take the "
                 "book "
                 "value the broker states on the row (Questrade, RBC) as "
                 "their ACB on the arrival date, said as ATTENTION. A "
                 "transfer VALUE that is a market value (IB) is never a "
                 "cost, and a stated book value of 0 is none either "
                 "(never a $0 lot): those shares stay out with no ACB, "
                 "said as "
                 "ATTENTION. A .tt purchase of the security in that "
                 "account dated on or before the arrival — the .tt SPLIT "
                 "lines before the arrival replayed, a .tt sale before it "
                 "(an earlier day, or earlier on the day by its time) consumed, and a move of your own out of the account before the arrival's day too, for the units no broker row accounts for (a move of your own back in is no such row: its units stand beside the spent purchase; unless units arrive in the account from outside it within 45 days after that move, this arrival included: a transfer row can post that late) "
                 "— for all its units, or a .tt OPENING "
                 "cost=unknown line for it (CA-ACB-11), covers it instead "
                 "(no book value, no ATTENTION). .tt purchases for some "
                 "of the units cover nothing: the arrival is said as "
                 "ATTENTION and NOT booked until the rest is declared. "
                 "The arrival is not an acquisition for the "
                 "superficial-loss window. A .tt NOTOWN line in the "
                 "receiving account's folder undoes one such pairing — "
                 "the two legs of the same units, within 10 days or the "
                 "slower kind — and never makes one: the transfer-in is "
                 "then an arrival from outside your books, the "
                 "transfer-out an ordinary one."),
            Rule(R.CA_XLIST_01,
                 "Two listings of one company's same class of shares (a "
                 "TSX line and its NYSE line, a US-dollar and a "
                 "Canadian-dollar line) are identical property: one ACB "
                 "pool, one security for the superficial-loss rule. "
                 "`tjs run` joins them itself, as a ticker.map TOBASE "
                 "line would, when a transfer journal pairs them uniquely "
                 "(an out-leg of one and an in-leg of the other in your "
                 "accounts, the same quantity, within 5 business days, "
                 "weekends not counted) and the exports' security "
                 "names are EQUAL word for word once normalised (case, "
                 "punctuation, abbreviations, broker wording — a "
                 "dealer's event and trade-confirmation wording such as "
                 "CASH DIV ON, UNSOLICITED, WE ACTED AS PRINCIPAL, AVG "
                 "PRICE, its desk codes (a share designator in it "
                 "kept) — and the "
                 "generic words COMMON / SHARES set aside) — the "
                 "corporate form (LP, CORP, TRUST, FUND differ) and every "
                 "share designator (class, voting, ADR, preferred, unit, "
                 "HEDGED ...) included; a name that is a subset of the "
                 "other, or states a designator the other leaves out, is "
                 "not joined. "
                 "A broker's explicit journal between the two listings — one "
                 "account, one day, the same quantity, both legs in the "
                 "broker's journal wording (RBC's TFR \"TRANSFER TO C$\" / "
                 "\"FROM U$\" with its J reference, IB's InterDepot, "
                 "Questrade's BRW JOURNAL POSITION) — compares the two "
                 "legs' OWN names on that day instead of every name "
                 "either listing ever had (a fund renamed later, a "
                 "listing another broker names with other designators), "
                 "and a corporate-form word (LTD, CORP, INC ...) that ENDS "
                 "one leg's name while the other ends with none (never a "
                 "form word inside a name, never LP: a partnership is "
                 "not the company), or a leading THE, or a "
                 "NEW after a generic share word (\"COM NEW\"), does not "
                 "block it; corporate forms both names state must agree, "
                 "every share designator counts, and a name of either "
                 "listing that names another company refuses. Legs that "
                 "pair on their day pair before legs days apart, and a "
                 "reference the broker writes on both legs of one "
                 "journal (RBC's J~ reference, Questrade's journal pair) "
                 "pairs those two and no others, inside their account, "
                 "before any other leg is looked at: another account's "
                 "transfer of the same listing on that day never "
                 "cancels one of them, and a leg left over from such a "
                 "pair pairs with legs of its own account only. A "
                 "listing that several "
                 "such journals map onto (the base-currency line, its "
                 "other-currency line under two symbols over the years) "
                 "is no ambiguity when the listings mapped onto it are "
                 "one security with each other too — each one's own "
                 "name equal to the shared listing's name of its day "
                 "word for word, or their own names agreeing as a "
                 "journal's legs' must (a PLC and a CORP that each match "
                 "a name stating no form are two listings, suggested), "
                 "and never when the names of the two listings state "
                 "different corporate forms (an LP and a CORP, or an LP "
                 "and a name with no form) even if each journal's legs "
                 "name the shared listing word for word; "
                 "and a transfer between two listings "
                 "such a journal joined is part of that join when its "
                 "legs' names agree as a journal's must. "
                 "Each join is a Warning naming the pair and "
                 "the `DISTINCT X Y` ticker.map line that undoes it. A "
                 "ticker.map rule renaming either listing, or a DISTINCT "
                 "line for the pair, always wins, read through the map's "
                 "rename lines (GLOBAL / TOBASE / JOURNAL): when they book "
                 "the out-leg as the in-leg's other listing (`TOBASE "
                 "QZB.US QZA.TO`, QZA.US in), or as the symbol they book "
                 "that other listing as, the in-leg is that listing too "
                 "and is joined to it in the base-currency books (the "
                 "base currency's listing kept: `TOBASE QZA.US QZA.TO`, "
                 "unless the map already renames QZA.TO; a Warning like "
                 "any join); a pair the map refuses whose legs' names "
                 "agree and which it books as two different symbols (no "
                 "DISTINCT line keeping them apart) leaves both legs "
                 "unpaired (units leaving one "
                 "security, arriving in another): a Warning naming both "
                 "legs and the line that books them as one, and `run "
                 "--strict` stops; anything less certain "
                 "stays a suggestion (`tjs ticker-map --suggest`) — "
                 "but two listings whose names name different companies "
                 "(no leading company word in common, nor the same "
                 "leading words once spaces and hyphens are set aside: "
                 "OPEN QZX and OPENQZX are one company, its names "
                 "compared word for word) are never joined "
                 "nor suggested, and a .US symbol whose rows name two "
                 "different companies, one of them a Canadian-listed "
                 "fund's US-dollar units, is a symbol collision: a "
                 "Warning and the EXTRACT line that gives the fund's "
                 "rows their own symbol (ROOT.U.TO), never a join "
                 "through it. In the native-currency books, which keep "
                 "the two listings apart (holdings, `tjs sanity`, the "
                 "native view), a journal between them moves the units with their share of the "
                 "pool's ACB, and the listing they join shows the later of the two listings' last "
                 "purchases and of their opening lots' dates, as one listing holding both purchases "
                 "does (the date its days held count from); only a listing never bought gives way "
                 "to the units journaled in, and one bought and sold out keeps its purchase."),
            Rule(R.CA_XLIST_02,
                 "Each listing's symbol is read from the evidence, not "
                 "the row currency alone: Questrade and RBC write a bare "
                 "ticker and a currency, and a broker may file one "
                 "listing on the other currency's row (Questrade files "
                 "interlisted shares that arrived from another broker "
                 "under the TSX ticker on a USD row). Such a symbol is "
                 "the other listing (ROOT.US read as ROOT.TO) when its "
                 "transfer-in is the unique arrival of a transfer out of "
                 "the same quantity within 5 business days, under an EQUAL name, "
                 "of the same ticker's other listing or of ANOTHER ticker "
                 "on the same currency's listing (two US tickers never "
                 "name one company's identical shares); or, for shares "
                 "that arrived on a USD row by a transfer the books do "
                 "not pair, when ROOT.TO is in the project's books under "
                 "an equal name (shares bought at the broker keep the "
                 "listing its USD trade rows name); or when the same "
                 "broker's ROOT.US was read as ROOT.TO in another of "
                 "your accounts on that account's own evidence, under an "
                 "equal name (the broker files that security's TSX "
                 "listing on USD rows): units that came in by a transfer "
                 "or a dividend reinvestment, and their sales — never "
                 "an account's purchase on a USD trade row, which keeps "
                 "the US listing. A dividend reinvestment (Questrade REI) of a bare "
                 "ticker on the other currency's row buys the listing "
                 "the account trades under the same name and root, as "
                 "the dividend it reinvests does. Never when a ticker.map line names the "
                 "symbol in any keyword (a rename, DELETE, DISTINCT, or a "
                 "lookup line: QUOTE, T1135, CRYPTO, STABLE, MULT, an "
                 "EXTRACT target; `DISTINCT ROOT.US ROOT.TO` keeps the row "
                 "currency's listing), when another broker that names "
                 "its listings trades ROOT.US, when a rename row joins "
                 "the two tickers, or when the account also holds the "
                 "other listing in another currency (then a TOBASE line "
                 "is suggested; when the map books the transfer's "
                 "out-leg as that other listing, the transfer journal "
                 "joins the two in the base-currency books instead, "
                 "CA-XLIST-01). The out-leg is read through the map's "
                 "rename lines (GLOBAL / TOBASE / JOURNAL): it is the "
                 "listing the books hold it as. Every row of the symbol in that "
                 "broker's exports of the account takes the listing; "
                 "each correction is a Warning, and `tjs ticker-map "
                 "--suggest` shows the equivalent explicit lines. A Questrade "
                 "split row is booked as before; where the "
                 "account's rows fit another reading of the lines it splits (the "
                 "names the exports use for each line and the shares each holds), "
                 "the run says both readings, the rows and the reason, no line "
                 "offered: a Warning to check, nothing refused."),
            Rule(R.CA_XLIST_03,
                 "A broker's currency journal between the Canadian-dollar "
                 "and US-dollar lines of one security (Questrade's BRW "
                 "rows \"<NAME> JOURNAL POSITION TO USD\" and \"<NAME> "
                 "JOURNAL POSITION FROM CAD BOOK VALUE: $X CNV@ r\", or "
                 "TO CAD / FROM USD: one account, one day, one name, the "
                 "same quantity) is not a disposition: the two lines are "
                 "identical property. `tjs run` joins them as a "
                 "ticker.map TOBASE line would (whether the account "
                 "keeps its transfers in the books, `transfers = true`, "
                 "or aside) — one ACB pool, one "
                 "security for the superficial-loss rule, the journal's "
                 "legs moving the units between the lines in the "
                 "holdings view — with one Warning per account naming "
                 "the `DISTINCT X Y` line that undoes it; a ticker.map "
                 "rule naming either line always wins. The US-dollar "
                 "line is the listing the account's own US-dollar rows "
                 "of the security use, else the TSX convention "
                 "SYMBOL.U.TO (taxjson/data/markets.toml; a ticker.map "
                 "EXTRACT or GLOBAL line overrides it). The journaled "
                 "units keep the pool's ACB (the Canadian-dollar cost of "
                 "the units bought); the book value the in-leg states "
                 "(in the in-leg's currency; the other leg's at the "
                 "stated CNV@ rate) is carried on the legs only where "
                 "they do not net. A journal leg with no partner is a "
                 "transfer leg of its own line, said as ATTENTION. The "
                 "journal's legs move units inside that account only: "
                 "they never pair with another account's transfer (a "
                 "transfer-in from outside the books, an in-kind move)."),
            Rule(R.CA_XLIST_04,
                 "A journal you declare in an account's .tt file, `JOURNAL "
                 "YYYY-MM-DD FROM TO QTY` (QTY units moved from listing "
                 "FROM to listing TO of one security inside that account: "
                 "a Norbert's gambit, a TSX line moved to its NYSE line), "
                 "is not a disposition: the two listings are identical "
                 "property, joined as a TOBASE line would (the listing in "
                 "the base currency is the one kept) when something "
                 "shows they are listings of one security: the two "
                 "symbols share one root (the symbol without its venue "
                 "suffix — a listing suffix of taxjson/data/markets.toml "
                 "— and, on a Canadian venue, without the US-dollar "
                 "line's .U: QZG.TO, QZG.U.TO and QZG.US are one root; a "
                 "class, warrant or unit designator is part of it: QZG.A "
                 "and QZG.B, QZG.WS and QZG.L are two roots; a depositary "
                 "receipt — a listing the line writes on a venue "
                 "markets.toml marks as listing receipts, a CDR on "
                 "Cboe Canada (QZG.NE), when the other is written on "
                 "another venue that lists none, or one the exports name "
                 "as a receipt (CDR, ADR after the name; a receipt word "
                 "inside the company's name, before its corporate form, "
                 "only when no name of the other has one) — is its own "
                 "security, never one root with the "
                 "share; two lines on the receipt venue, QZG.NE and "
                 "QZG.U.NE, are one root) or some name the "
                 "exports give each agrees as a broker journal's two "
                 "legs' names must (CA-XLIST-01), and no name of one "
                 "names another company than every name of the other. "
                 "Otherwise the line stops the run: a deliberate join of "
                 "two symbols is a ticker.map `TOBASE FROM TO` line (the "
                 "line is then booked). The same holds in a US project "
                 "(US-XLIST-03). Its two transfer legs are booked with the "
                 "account's transfer evidence, never as a purchase or a "
                 "sale: the holdings view moves the units, the missing-"
                 "history checks read the journal's days as a journal's "
                 "(buys before sales whatever the broker's clock): the "
                 "legs' own days and, in that account within 5 business "
                 "days of them, the one nearest day whose trades are the "
                 "journal's own: its units of the listing it moves FROM "
                 "bought and of the listing it moves TO sold (a gambit's "
                 "trades, its legs dated the settlement day; opposite "
                 "trades of another quantity or direction are not its "
                 "own) — for a broker's or a .tt journal; a legacy "
                 "ticker.map JOURNAL line names its days of a buy of one "
                 "listing and a sale of the same quantity of the other. "
                 "A TOBASE line names no "
                 "journal day (it says two listings are one security, not "
                 "that units moved), and a sale and a rebuy of one "
                 "listing is never a journal: such a day keeps the "
                 "clock, and a sale with no purchase before it is "
                 "missing history (the run names the .tt JOURNAL line to "
                 "add if the units were journaled). The legs "
                 "move units inside that account only: they cancel each "
                 "other (or the broker's leg the line stands beside) and "
                 "never pair with another account's transfer — not as a "
                 "move of your own, not as the end of a transfer-in from "
                 "outside the books (CA-ACB-TRANSFER-BV), not as an "
                 "in-kind move to or from a plan (CA-INKIND-01); the "
                 "same holds for a broker's journal pair (Questrade's "
                 "BRW pair, RBC's J~ reference on its TFR legs; a "
                 "reference several legs share is one journal when its "
                 "out-legs name one listing and its in-legs one, moving "
                 "the same units within 5 business days — a journal the "
                 "broker split over rows). A journal "
                 "whose two legs the broker's rows already hold (the "
                 "account's out-leg of FROM and in-leg of TO, the same "
                 "quantity, within 5 business days) is booked from them, "
                 "not twice (an Info line); with one leg there, only the "
                 "other is booked. A ticker.map rule naming either "
                 "listing wins; a DISTINCT line keeps them two securities "
                 "(a Warning). An option contract or a future is never "
                 "journaled: such a line is refused, as is one dated in "
                 "the future or moving an implausible quantity. Two "
                 "identical lines are one journal (a Warning), and a "
                 "line moving MORE units than a journal the broker's "
                 "rows already hold between the same two listings on "
                 "the line's date stops the run (it would move those "
                 "units twice); one dated a business day from that "
                 "journal's legs, or on its trades' day, is booked and "
                 "said as a Warning naming both (date it as the broker's "
                 "journal to restate it); a line on another date is "
                 "another journal, and so is a line ending `separate`: "
                 "booked in full, never settled against the broker's "
                 "legs nor said as a restatement. The legacy "
                 "ticker.map `JOURNAL FROM TO` "
                 "line is read as `TOBASE FROM TO`, said once per run; "
                 "`tjs format-map --write` rewrites it."),
            Rule(R.CA_XLIST_05,
                 "Two listings are never joined on their names alone, but "
                 "a loss on one listing in a taxable account, in the tax "
                 "year, with another listing of the same root (QZG.TO, "
                 "QZG.U.TO, QZG.US; a class share's root also without "
                 "its class letter: QZG.B.TO and QZG.US) bought within 30 "
                 "days before or after it (settle dates) in any of your "
                 "accounts, taxable or registered, and still held at the "
                 "end of day 30 (a split or consolidation scales the "
                 "units held), is a "
                 "possible superficial loss when the exports name the "
                 "two listings EQUALLY word for word once normalised "
                 "(CA-XLIST-01) — the names of the loss's own rows and "
                 "the purchase's own rows (their account and broker; a "
                 "listing another broker names with other share wording "
                 "says nothing about them) — or name one company with "
                 "names that differ ONLY in the voting-share phrase one "
                 "of them ends with (SUBORDINATE VOTING beside none: a "
                 "broker's style, or two classes; the same words inside "
                 "a company's name are its name), when no name of either listing "
                 "states a class letter or a second voting class (never "
                 "for a depositary receipt or two companies): a Warning "
                 "naming the ticker.map line that "
                 "makes them one security (`TOBASE FROM TO`, the loss "
                 "then denied) and the one that keeps them two "
                 "(`DISTINCT A B`); `tjs ticker-map --suggest` offers "
                 "the TOBASE line "
                 "and `run --strict` stops until the map has one of the "
                 "two. Nothing is denied until then; a listing with no "
                 "name in the exports (a .tt-only book) is not flagged. A "
                 "DISTINCT line naming the US listing bare (`DISTINCT "
                 "QZG QZG.TO`) answers it: beside a share listing a bare "
                 "ticker also names the US listing, QZG.US, as every "
                 "parser spells a broker's bare US ticker (an Info "
                 "line says so); a GLOBAL or TOBASE line so written is "
                 "not re-read (it would join pools): a Warning names "
                 "the line to write."),
            Rule(R.CA_XLIST_06,
                 "The interlisted master that ships with taxjson (a TSX or "
                 "TSX Venture share and its US exchange and OTC listings "
                 "of the SAME share class, checked against OpenFIGI's "
                 "share-class FIGI; a depositary receipt — a CDR, an ADR "
                 "— is never paired) gives each Canadian project a "
                 "tobase.map beside ticker.map (in a multi-year project "
                 "one file beside the year folders that every year reads, "
                 "`[settings] tobase_map`; each year's ticker.map still "
                 "wins): one `TOBASE US CA` line "
                 "per pair, read as if written in ticker.map — one ACB "
                 "pool, one security for the superficial-loss rule "
                 "(identical property), booked under the issuer's home "
                 "listing (the US line of a company the master knows is "
                 "domiciled outside Canada: its dividends and T1135 "
                 "status stay foreign). ticker.map wins: a pair is not "
                 "applied when a ticker.map rule decides one of its "
                 "listings (a TOBASE, JOURNAL, GLOBAL, DELETE or dated "
                 "RENAME of either, a TOBASE booking another listing "
                 "under the one the pair would move, a DISTINCT pair), "
                 "with an Info line when the two disagree. A TSX Venture listing and its "
                 "TSX spelling (X.V, X.TO) are one listing for every "
                 "TOBASE and DISTINCT line of either file. An ended "
                 "interlisting keeps its line (`until=`), and a row in "
                 "an ended listing dated after it is a Warning: the "
                 "ticker may now name another security; when the master "
                 "knows the ticker names another security today "
                 "(`reused_by=`), every row of it is a Warning, whatever "
                 "its date. A listing the master retracts (shipped in "
                 "error) leaves the master for good, and `tjs "
                 "update-tobase-map` removes its line unless you edited "
                 "it. The effect of the home listing: a foreign issuer's "
                 "TSX-held units (booked under the US line) are foreign "
                 "property and pay foreign dividends; a Canadian issuer's "
                 "NYSE- or Nasdaq-bought shares and their options "
                 "(booked under the TSX line) are not foreign property "
                 "and pay Canadian dividends. A TSX fund's US-dollar line "
                 "(X.U) of the same units is booked under its CAD line "
                 "(X). Look-alike listings need no DISTINCT line: two "
                 "listings are never joined because their letters match "
                 "(only a broker's journal evidence or a TOBASE line "
                 "joins). A depositary receipt the master knows (a CDR "
                 "whose root is a US ticker) stays apart from its US "
                 "share with no line: a journal between the two is never "
                 "joined (a .tt JOURNAL line between them stops the run, "
                 "a deliberate join being a ticker.map TOBASE line), and "
                 "neither `ticker-map --suggest`, a MAP-GAP nor the "
                 "cross-listing loss radar (CA-XLIST-05) pairs them. "
                 "`tjs update-tobase-map` retracts the DISTINCT lines "
                 "earlier versions wrote for them (unless you edited "
                 "one)."),
            Rule(R.CA_ACB_11,
                 "Shares sold with no purchase in your files (bought "
                 "before the data starts) are opened at an unknown cost "
                 "by a dated line `OPENING <date> <SYMBOL> <qty> "
                 "cost=unknown` in the account's .tt files (written by "
                 "`find-missing-history --write-missing-history`; with "
                 "exports shared by every year, one record for every "
                 "year; the older missing_history.json is no longer "
                 "read — `tjs migrate` converts it). Sales that draw "
                 "on them have an unknown cost — they are listed for "
                 "manual reporting and left out of the totals, with no "
                 "superficial-loss test, until the position is fully "
                 "sold: the engine computes such a sale at the cost the "
                 "pool has (nil for the opened units) and marks it, the "
                 "run routes it to the gains file's manual-reporting "
                 "section, and the run's closing list and `tjs checklist` "
                 "(missing-history) name each one of the tax year with "
                 "the cost to add — on the OPENING line (CA-OPEN-01) or "
                 "by `tjs opening`; one you report by hand is answered by "
                 "`tjs checklist --done missing-history`. "
                 "The line opens its quantity on its date (on the "
                 "symbol the units carried that day), never sized from "
                 "the rows, and its units are held even when no later row "
                 "trades them (a holding kept, or one that only pays "
                 "income). Options opened this way and exercised or "
                 "assigned pass the unknown cost on: the shares they "
                 "deliver have an unknown cost too (their sale is listed "
                 "for manual reporting), and the sale an exercised put or "
                 "an assigned call makes is listed the same way. Its "
                 "symbol goes "
                 "through ticker.map and "
                 "tobase.map as the rows do: the base-currency books pool "
                 "it with its TOBASE target, the native-currency views "
                 "keep the listing they trade. A position that goes short "
                 "again once the opening is used up, or before the line's "
                 "date, is flagged, and so is a line whose rows never go "
                 "short without it (its purchase is in the books now: "
                 "it still opens its units until it is deleted). A "
                 "negative <qty> declares a short sold before the data, "
                 "its proceeds unknown: the short has its own pool, never "
                 "netted against a long of the security, the buys that "
                 "close it are listed for manual reporting and add no "
                 "long. A trade the broker marks CLOSE (IB code C, RBC "
                 "COVER SHORT.) never opens a position: the units the "
                 "account's own position backs close it, and the rest "
                 "closed a position opened before the files, so the run "
                 "books them as such a line would, with no line: a marked "
                 "sale's units past the shares held are sold at an "
                 "unknown cost and open no short, a marked purchase's "
                 "units past the short are the cover of a short sold "
                 "before the data and add no long; each is listed for "
                 "manual reporting, out of the totals, and the run says "
                 "it (`run --strict` stops; the readiness record: "
                 "`unknown-cost`, and `unbacked-cover` for a purchase). A "
                 "row coded C;O whose order began with nothing to close "
                 "is such a row whole (the broker does not say how much "
                 "of the fill closed). The line, or the missing rows, "
                 "leave the same books; `--write-missing-history` drafts "
                 "the line.",
                 cont=True),
            Rule(R.CA_ACB_12,
                 "A loss within 30 days (settle dates) of such a sale, or "
                 "such a sale at a loss with a purchase in that window, is "
                 "flagged for a manual superficial-loss check.",
                 cont=True),
            Rule(R.CA_ACB_15,
                 "A broker's own figure for such shares — IB's Basis on a "
                 "sale it codes closing, with its Closed Lots when the "
                 "statement lists them, or the book value a transfer-in "
                 "states (Questrade, RBC) — is evidence, never booked. `find-missing-history "
                 "--write-purchases` drafts it as .tt purchase lines in a "
                 "file the run does not read (inputs/<account>/"
                 "purchases_draft.tt.txt); a line you keep (renamed to "
                 ".tt) is your own statement of the cost. IB's figure is "
                 "the cost of the lots IB closed (FIFO), not the ACB, "
                 "which averages every identical share in all your "
                 "taxable accounts (s.47); a non-CAD cost is converted at "
                 "the Bank of Canada rate of the line's date — the "
                 "purchase's settlement date under tax_date settle (a lot "
                 "IB lists, dated by its trade, is drafted on its "
                 "settlement date) — so a draft without lot detail leaves "
                 "that date as a placeholder the run refuses until you "
                 "fill it in."),
            Rule(R.CA_OPEN_01,
                 "An opening balance (`tjs opening`, a .tt OPENING "
                 "line from a broker's positions report) sets a position "
                 "and its cost on the snapshot day: its shares and cost "
                 "join the s.47 pool (CA-ACB-01), but it is not a "
                 "purchase — never a superficial-loss replacement and "
                 "never 'acquired in the window' (its shares do count as "
                 "held at the end of day 30). A lot date on the line is "
                 "shown (days held, Schedule 3's year of acquisition) and "
                 "does not change the pooled ACB; when it falls within 30 "
                 "days of a loss, the loss is flagged for a manual check "
                 "(that purchase was real). Of two opening lots in one "
                 "holding the later date is shown, and so when a rename "
                 "or a journal between listings merges two holdings "
                 "(CA-ACB-RENAME, CA-XLIST-01). The broker's book cost is "
                 "used as it is: it may leave out a superficial loss, a "
                 "return of capital or the same shares in another "
                 "account (`tjs sanity` compares costs)."),
            Rule(R.CA_OPEN_02,
                 "A cost the report states in another currency is "
                 "converted at the Bank of Canada rate of the snapshot day "
                 "(an approximation of the purchase days' rates); a "
                 "broker's book cost in Canadian dollars for a foreign "
                 "listing is used as the broker converted it — the "
                 "report's currency decides.", cont=True),
            Rule(R.CA_OPEN_03,
                 "The snapshot replaces the account's earlier history of its symbols: the "
                 "account's other trade, transfer, split and cost-adjustment rows of a snapshot "
                 "symbol (or of one renamed into it on or after the row's own date, whichever "
                 "account's books carry the rename: a ticker reused after its rename is another "
                 "holding and keeps its rows) dated on or before the snapshot day are left out "
                 "of the books (income rows stay; other symbols and other accounts keep "
                 "theirs), so no share is counted twice. A `.tt` line `OPENING <date> <SYMBOL> "
                 "<qty> cost=unknown` dated on or before the snapshot day is such a row: the "
                 "snapshot replaces it, nothing is opened at an unknown cost, and the run names "
                 "the line as ATTENTION (a line one pass would replace and another open stops "
                 "the run, naming the line, both readings and the remedy: only another "
                 "account's rename row ties it to the snapshot, so the books that pool the "
                 "accounts replace it and the account's own books cannot; the `RENAME` line the "
                 "refusal prints, in that account's .tt file, or deleting the line, settles it; "
                 "and a buy of the tax year that the snapshot's units do not account for once "
                 "the line's are taken off stops the run as inconsistent input). A sale of the "
                 "tax year among them, or a buy of the tax year that closes a short position (a "
                 "cover, read from the position walked back from the snapshot's, undoing each "
                 "split of the security once whichever account's rows carry it), stops the run, "
                 "and so does a return of capital of the tax year among them that may have gone "
                 "beyond the ACB (a gain of its year, CA-ACB-07, that the snapshot's cost "
                 "cannot carry): one received with no shares held, or that left the cost — "
                 "walked back from the snapshot's, undoing the buys and cost adjustments "
                 "between — at nil or unknown (another currency, a transfer or a sale between). "
                 "A taxjson.toml [[distributions]] return of capital dated before the snapshot "
                 "is not applied (the snapshot's cost stands for it) and is named as ATTENTION; "
                 "one dated on the snapshot day itself is applied on top of the snapshot's cost "
                 "(a year-end statement's book cost often does not carry it yet) and said in a "
                 "NOTE, to be removed if the statement's cost does. An option exercised or "
                 "assigned on or before the snapshot day into a snapshot symbol, its share leg "
                 "left out, adds its premium to nothing: the snapshot's cost holds it "
                 "(s.49(3)). One symbol has one snapshot date per account."
                 " When a replaced plain trade and a retained trade after the snapshot "
                 "both match the delivery at the strike, the run stops as ambiguous. Write"
                 " the actual share delivery as ASSIGN and include its premium in the "
                 "snapshot's cost only if that delivery preceded the snapshot; a marked "
                 "later delivery receives the premium itself.", cont=True),
        ]),
        ("Dispositions (Schedule 3)", [
            Rule(R.CA_DISP_01, "Gain = proceeds - ACB - outlays."),
            Rule(R.CA_DISP_02,
                 "taxjson reports full gains; half the net gain is "
                 "taxable, which you apply on Schedule 3 (line 12700).",
                 cont=True),
            Rule(R.CA_DISP_03,
                 "Line 4 (13199/13200): shares, fund units and other "
                 "securities. Line 6 (15199/15300): options and futures. "
                 "Line 7 (15200/15301): accounts marked crypto, from 2025; "
                 "on 15199/15300 before. The 2024 form splits Part 3 by "
                 "the disposition's date (its tax_date): Period 1, "
                 "January 1 to June 24, 2024, on 10689/10690 (shares) "
                 "and 10693/10694 (options, futures, crypto and other "
                 "properties); Period 2 on the codes above. A security "
                 "sold in both periods has a row in each; slip gains go "
                 "on 17399/17599 (Period 1) and 17400/17600. A 2024 "
                 "close-year lock written before the split is compared "
                 "on the Period 2 codes."),
            Rule(R.CA_DISP_04,
                 "A short sale's gain or loss is realized when it is "
                 "covered. A short the broker marks as one (RBC "
                 "\"SHORT.\" / \"COVER SHORT.\", an IB sale coded O, "
                 "a buy coded C) is a position of its own: opening it "
                 "never sells shares you hold, in that account or "
                 "another, and a purchase in another account never covers it. A purchase the broker does not mark covers the "
                 "account's short only while the account holds no long, and by its broker's convention (docs/brokers.md): in an RBC export, which marks a short account's trades in the description (\"SHORT.\" / \"COVER SHORT.\"), only the marked purchase closes the short and every unmarked purchase is a long purchase, whatever file it is in; an IB or Questrade row, a .tt line and the generic importer's rows cover as said. A marked cover that finds the short already covered by an unmarked purchase, and an account whose rows end long and short the same shares, are said (ATTENTION), the rows named. A row that does both is two parts, its "
                 "money pro rata: a buy past the account's short buys "
                 "long with the rest, and a sale coded C;O past the "
                 "account's own long opens a short with the rest."),
            Rule(R.CA_DISP_05,
                 "Cash-settled options (no stock leg) realize their gain "
                 "or loss on the option itself.", cont=True),
            Rule(R.CA_DISP_06,
                 "A written option's premium is shown gross as proceeds, "
                 "with the write's commission and fee as an outlay, as for a sale (the gain is the "
                 "same), under every premium timing: at the write (grant timing), at its buy-back or expiry "
                 "(close timing; the buy-back's cost, its own commission in it, the ACB), and in the shares' sale when a call is assigned (CA-OPT-06); a call assigned into a short of the shares stays netted in the short sale, as a short sale's opening commission."),
            Rule(R.CA_DISP_07,
                 "`form-export` gives Schedule 3's year of acquisition as "
                 "the sale's trade date less the days held, counted on "
                 "trade dates: a buy traded in late December that settled "
                 "in January shows the December year."),
            Rule(R.CA_DISP_08,
                 "PROCEEDS and GAIN are each the figure as taxjson holds it cut half up to the cent, OUTLAYS its own "
                 "cut, and the ACB the row's footing residual, never below 0.00 on a sale (a deemed gain's nil-reset, "
                 "CA-ACB-07, keeps its negative ACB): below it, OUTLAYS gives what the ACB lacks, and a row whose "
                 "OUTLAYS is 0.00 too does not foot and says so. A net commission rebate (a negative commission or "
                 "fee) is not an outlay: it stays netted in the proceeds, so OUTLAYS is never negative."),
        ]),
        ("Superficial loss (s.54)", [
            Rule(R.CA_SL_01,
                 "A loss is denied when identical property is acquired "
                 "within 30 days before or after the sale (counted on "
                 "settle dates, whatever tax_date says)"),
            Rule(R.CA_SL_02, "and is still held at the end of day 30,",
                 cont=True),
            Rule(R.CA_SL_03, "in your taxable or sheltered accounts.",
                 cont=True),
            Rule(R.CA_SL_04,
                 "(A spouse's or controlled corporation's trades count only "
                 "when given: `taxjson-gains --affiliated`, or in a project "
                 "their account declared type = \"sheltered\", which "
                 "denies the loss for good and lists that account as if it "
                 "were your registered plan.)", cont=True),
            Rule(R.CA_SL_05,
                 "A long call on the shares is identical property to them "
                 "(a right to acquire, s.54 para (i)), at its contract size "
                 "(100 shares for a standard equity option — ASSUMED, and "
                 "noted once per root, when a non-IB export does not state "
                 "it; a mini's 10 when the row's own amount shows it; a "
                 "ticker.map `MULT ROOT N` line overrides). A root that drops "
                 "the share class (SAMPLD "
                 "for SAMPLD.B.TO) names that class line, never a preferred series, a "
                 "warrant, a right, a debenture or a note (SAMPLD.PR.A, SAMPLD.WT)."),
            Rule(R.CA_SL_06,
                 "Shares never replace an option; an option is replaced "
                 "only by the identical contract; a put never replaces "
                 "the shares.", cont=True),
            Rule(R.CA_SL_14,
                 "A warrant or right bought in the window is flagged for a "
                 "manual superficial-loss check only (the shares it "
                 "converts into are not in the books).", cont=True),
            Rule(R.CA_SL_15,
                 "So is a call on an adjusted option series (root + digit, "
                 "e.g. SAMPLE1) or a futures option on the loss's futures "
                 "contract, however it is spelled (never sized as 100 "
                 "units), and a call bought before the window and still open at day 30 "
                 "where shares bought in the window were sold again by then (whether that "
                 "older right makes the loss superficial is not settled). Nothing is denied for a flag, so `tjs "
                 "wash-sales` lists each one and the checklist's "
                 "wash-reviewed step stays open until you decide them.",
                 cont=True),
            Rule(R.CA_SL_07,
                 "Only acquisitions of long property count: writing an option or shorting again never "
                 "replaces, including after a loss on covering a short; buying back a written option "
                 "closes an obligation (CA-OPT-12) and acquires nothing. A share short's cover replaces "
                 "only by shares bought past the short." + _CA_EXCHANGE_ACQUISITION),
            Rule(R.CA_SL_08,
                 "CRA's formula, for each sale on its own: denied units = the least of "
                 "the units sold, the units acquired in the window and the units held "
                 "at the end of day 30 — the last two taken per holder (your taxable "
                 "accounts as one pool, each registered or affiliated account alone; a "
                 "call at its contract size) and summed; a move of your own between two "
                 "of those accounts carries its units, the ones acquired in the window "
                 "still counted as such where they are held at day 30, older ones "
                 "never, a sale or move taking the older first; units in transit when day 30 "
                 "ends are held by the account they go to (CA-SL-16). The same held unit may "
                 "back the denials of two sales. A sale split into fills (one account's "
                 "sales of one trade day that settle on one day, with no buy between "
                 "them) is one sale: its fills share the denial pro rata, its denied "
                 "units are drawn on the replacements once, for the sale as a whole, in "
                 "the order of CA-SL-10 (each holder up to the units it holds at day "
                 "30) and each fill takes its units' share of every replacement's draw, "
                 "whichever fill is listed first or priced lower; the sale's moment is "
                 "its last losing fill, where a replacement's ACB is raised. Fills of "
                 "one trade day that settle on different days are separate sales, each "
                 "with its own window (CA-SL-01). A held call contract counts once "
                 "however often its series was bought and sold in the window. The "
                 "denied part is loss x (those units / units sold)."),
            Rule(R.CA_SL_09,
                 "The denied amount is added to the ACB of the replacements held at the end of day 30 (an "
                 "acquisition whose position is sold out again before day 30 is no replacement; the others take it "
                 "in CA-SL-10's order, each up to what it opened) (an acquisition under an old ticker inside the "
                 "window is a replacement like any other: it takes the addition on the old ticker's pool and a "
                 "later rename or merger carries it into the symbol) from their acquisition, or the loss sale if "
                 "later: a sale listed after it at the same moment uses the raised ACB, a sale from that "
                 "position between then and day 30 carries its pro-rata share as from any pool (its own loss can "
                 "be denied again), and it comes back when they are sold. If the replacement is in a sheltered "
                 "account, that part is lost for good; one bought by an affiliated person (--affiliated) is "
                 "denied on your return too, and that person adds it to their own ACB (s.53(1)(f)). "
                 "For an exchange after the loss, the addition lands immediately after its event, including an existing destination pool; an earlier exchange's addition follows the loss sale."),
            Rule(R.CA_SL_19,
                 "When no acquisition opened the position held at day 30 (the shares bought in "
                 "the window were sold out again by day 30, by the loss sale itself or after "
                 "it, and the shares held then came by a pure rename from an old "
                 "ticker where they were bought before the window, by an opening balance, a "
                 "listing journal or a move of your own), the denied amount waits, from the "
                 "loss sale or that sell-out, on the symbol's pool while it holds no long "
                 "position (flat, or sold short: the addition is the long position's, never "
                 "a short's, CA-SL-07) and is added, once, to the long position it next "
                 "opens.", cont=True),
            Rule(R.CA_SL_10,
                 "Replacements are matched in acquisition order: acquisitions after "
                 "the sale first, then earlier ones, latest first. Acquisitions at the "
                 "same moment go to your taxable accounts first, then sheltered, "
                 "then affiliated, then in the export's row order (accounts in name "
                 "order); an acquisition listed after a sale at the same moment is a "
                 "acquisition after it; one between two fills of a sale is an acquisition "
                 "before it (the sale's moment is its last losing fill)."),
            (Rule(R.CA_SL_12,
                  "A loss on buying back a written option (or, under "
                  "grant timing, on a write whose commission exceeds its "
                  "premium) is superficial when the same option is "
                  "bought, and still held at day 30, within the window "
                  "(option_buyback_loss_superficial = true).",
                  keys=("option_buyback_loss_superficial",))
             if buyback else
             Rule(R.CA_SL_11,
                  "A loss on buying back a written option (or, under "
                  "grant timing, on a write whose commission exceeds its "
                  "premium) is exempt from the rule under either premium "
                  "timing (option_buyback_loss_superficial = false).",
                  keys=("option_buyback_loss_superficial",))),
            Rule(R.CA_SL_13,
                 "Crypto follows the same rule, pooled across exchanges "
                 "when two or more crypto accounts are configured."),
            (Rule(R.CA_SL_17,
                  "A registered account's transfer in or out (one no "
                  "move between your own registered accounts and no "
                  "zero-net journal pairs) is booked as an acquisition or "
                  "disposition on its date. A transfer-in inside a loss's "
                  "window stops the run until it is declared: a DECLARED "
                  "counter-TRANSFER .tt pair for a custody move, a "
                  "BUYSELL dated the true day for an in-kind contribution "
                  "(transfers_as_acquisitions = true).",
                  keys=("transfers_as_acquisitions",))
             if xfer_acq else
             Rule(R.CA_SL_16,
                  "A registered account's transfer in or out is a move "
                  "between accounts, not an acquisition or disposition: "
                  "its shares count as held at day 30, but it never "
                  "replaces a loss, whatever trades sit near it. One "
                  "warning per run lists each transfer-in inside a "
                  "taxable loss's window, and each netted move (between "
                  "two registered accounts, or a zero-net cluster in "
                  "one) with a leg inside it — one leg may have been a "
                  "contribution; an in-kind contribution or a "
                  "purchase recorded as a BUYSELL is counted "
                  "(transfers_as_acquisitions = false). Shares bought in the window and sent to an "
                  "account the files do not show are taken as still held: the warning names that "
                  "transfer where a denial rests on it, since a sale at the other broker would change "
                  "it. Not so, nor for shares in transit on day 30, where a registered account was ever "
                  "short or a taxable one got shares by a transfer or a .tt line near the loss, or where "
                  "the sender took them back by then or they may be what arrived in another registered one.",
                  keys=("transfers_as_acquisitions",))),
            Rule(R.CA_SL_18,
                 "A filing position against one denial is yours, not the "
                 "law's test: a .tt line `ALLOWLOSS <sale date> <symbol> "
                 "[<qty>] [settled=<date>] reason=\"...\"` in the taxable "
                 "account that sold keeps that sale's loss allowed, and no "
                 "ACB is raised for it (no double benefit); the replacement "
                 "units it would use stay used, so every other sale's "
                 "denial is unchanged. The line names a whole sale by its "
                 "trade or its settlement date, or by both: with "
                 "`settled=` the date is the trade date only. Its units, "
                 "when given, are the sale's total (one fill of a same-day "
                 "sell-down names none). A line naming no denied sale, or "
                 "two, or the same sale as another line (with and without "
                 "units, by trade and by settlement date), stops the run; "
                 "for two, the message gives each sale's own line (its "
                 "trade date, with `settled=` where that date names another "
                 "denied sale of the same units) or says none does (one "
                 "day's sell-down a purchase splits into sales of the same "
                 "dates and units); "
                 "each position is a Warning on every run and listed with "
                 "the denial the rule would make (`tjs sum` FILING "
                 "POSITIONS, `wash-sales` and its --explain trace, "
                 "`audit`, `carryover`, `handoff`, the checklist) and "
                 "noted on its Schedule 3 row in `form-export` (text, "
                 "--json, --csv): the row claims the loss, its ACB not "
                 "reduced by the denial."),
            Rule(R.CA_SL_20,
                 "Funds you declare look-alikes in ticker.map (`SIMILAR A "
                 "B [C ...]`: two or more share listings with their "
                 "suffix, never an option or a future — two issuers' "
                 "funds on one index, a fund and its Canadian wrapper; "
                 "lines sharing a symbol are one group, a member a GLOBAL "
                 "or TOBASE line moves is read under its booked symbol) "
                 "stay separate securities: their own ACB pools, nothing "
                 "denied, since s.54 reaches identical property only "
                 "(IT-387R2) and whether such a fund is one is your call. "
                 "A loss on one in a taxable account, in the tax year, "
                 "with another bought within 30 days before or after it "
                 "(settle dates) in any of your accounts, taxable or "
                 "registered, and still held at the end of day 30 is a "
                 "Warning of every `tjs run` naming the pair, the "
                 "dates and the line (`--strict` never stops for it), "
                 "written to work/similar.state and listed by the "
                 "checklist's wash-reviewed step as a manual decision; "
                 "`buy-check` and `sell-check` add a caveat line (SAFE*, "
                 "never UNSAFE) when a similar fund was sold at a loss, "
                 "or bought, inside the window; `rebuy` names the similar "
                 "listings a buy of which is flagged, not counted; "
                 "`wash-radar` lists each group's statuses."),
        ]),
        ("In-kind moves to and from registered plans", [
            Rule(R.CA_INKIND_01,
                 "A move of shares between a taxable account and a "
                 "registered account (RRSP, RRIF, TFSA, FHSA, RDSP, "
                 "LIRA/LIF ...) is an in-kind contribution or withdrawal, "
                 "not a custody move: the run pairs a taxable account's "
                 "transfer-out with a registered account's transfer-in "
                 "(or the reverse) of the same security (after ticker.map) "
                 "and quantity within 10 days, across brokers. Legs of one "
                 "account pair first (a journal), then legs of the same "
                 "kind — taxable with taxable, registered with registered, "
                 "the closest date first: a move of your own — across the "
                 "whole project, and only then a taxable leg with a "
                 "registered one. That pair is booked only when neither "
                 "leg has another plausible partner (a leg of either kind "
                 "of the same security and quantity in the window): else "
                 "it is listed NOT booked as ambiguous, naming both "
                 "candidates and the line that settles it (`run --strict` "
                 "stops). A .tt `INKIND` line in the taxable account's "
                 "folder declares and values the move of its transfer row "
                 "(`plan=` picks the plan's leg; with no leg of the "
                 "quantity, the plan's legs that add up to it, else a plan "
                 "outside the project), and `INKIND <date> <symbol> <qty> "
                 "plan=own` declares the row a move of your own. A taxable "
                 "transfer row left unpaired while a registered account "
                 "moved the same security the other way in other "
                 "quantities in the window (a delivery in parts) is warned "
                 "about, not booked (`run --strict` stops). A taxable "
                 "leg and a registered leg of the same security and "
                 "quantity further apart — the in leg 11 to 45 days "
                 "after the out leg, neither with another candidate so "
                 "far apart — are listed NOT booked with the `INKIND` "
                 "line that books them (`run --strict` stops); with the "
                 "line the move takes that registered leg. One warning "
                 "per run lists each move, its value and its source, and "
                 "the gain or the denied loss."),
            Rule(R.CA_INKIND_02,
                 "A contribution in kind is a disposition at fair market "
                 "value on the transfer date (the taxable account's row): "
                 "booked as a sale at that value; a gain is taxed (CRA "
                 "T4040, RC4466)."),
            Rule(R.CA_INKIND_03,
                 "A loss on it is denied for good (s.40(2)(g)(iv): a disposition to an "
                 "RRSP, RRIF, TFSA, FHSA or RDSP trust; an account whose plan is not named is "
                 "taken as one): nil, not a superficial loss, never added to any ACB; `sum "
                 "--details` and form-export name it alone (\"denied: contribution to a "
                 "registered plan\"); DENIED (INFO) adds it (information only). A contribution "
                 "to an RESP or PRPP is a sale whose loss is an ordinary one, and the plan's "
                 "acquisition is its replacement (CA-INKIND-04): superficial and lost for good when "
                 "the plan holds the shares at day 30, allowed otherwise (CRA 2010-0352921E5).",
                 cont=True),
            Rule(R.CA_INKIND_04,
                 "The plan's acquisition is an acquisition of identical "
                 "property for s.54 on its own transfer date (the "
                 "`INKIND` line's date when a line declares the move, "
                 "as the taxable side's sale has it), whatever "
                 "transfers_as_acquisitions says: a taxable loss on the "
                 "same security within 30 days before or after it, with "
                 "the plan still holding at day 30, is superficial and "
                 "lost for good (CA-SL-09). "
                 "What a plan outside the project holds is that acquisition, a "
                 "contract at the size its transfer states, less the "
                 "withdrawals declared from it, in the units a split since left."),
            Rule(R.CA_INKIND_05,
                 "A withdrawal in kind is an acquisition by the taxable "
                 "account at fair market value on the transfer date (its "
                 "ACB; an acquisition for s.54). From an RRSP or RRIF "
                 "that value is also income on the T4RSP / T4RIF, from a "
                 "TFSA it is not taxed; from an RESP a refund of "
                 "contributions is not taxed, while a payment of the "
                 "plan's income or grants is an educational assistance "
                 "payment (the student's T4A) or an accumulated income "
                 "payment (the subscriber's T4A), and the transfer row "
                 "does not say which: the warning says so; the books "
                 "hold capital property only and do not book the income."),
            Rule(R.CA_INKIND_06,
                 "The fair market value, in order: the `INKIND` line; the "
                 "market value the broker states on the transfer row (IB's "
                 "Transfers `Market Value` — a value, never a cost "
                 "elsewhere, CA-ACB-"
                 "TRANSFER-BV); else Yahoo's close on the date (or the last "
                 "one before it), marked ESTIMATED (split-adjusted), in the "
                 "currency Yahoo names (pence, cents and agorot converted "
                 "to pounds, rand and shekels; on a market that quotes in "
                 "them — .L, .JO, .TA — a close that names no unit, or a "
                 "unit taxjson does not know, is not used). It is "
                 "converted at the Bank of Canada rate of the date like any "
                 "row. With TAXJSON_OFFLINE and no cached close the run "
                 "stops and names the INKIND line to add; a move with no "
                 "value is listed NOT booked (`run --strict` stops)."),
        ]),
        ("Options (s.49)", prem + [
            Rule(R.CA_OPT_06,
                 "Exercise or assignment: the premium folds into the "
                 "shares' cost or proceeds (s.49(3) for a call, s.49(3.1) "
                 "for a put; the grant year is amended under s.49(4)). "
                 "An assigned call's sale shows the premium received, gross, in its proceeds and the write's commission (and the assignment row's own) among its outlays, as a write shows them (CA-DISP-06): the gain is the same net or gross; a call assigned into a short of the shares (none held, or the part of the delivery past those held) keeps the premium net in the short sale's proceeds, as a short sale's opening commission; a put's premium lowers the shares' cost net of its commission, the same ACB as gross with the commission added. The contract assigned is one written in the assignment's own account (its earliest "
                 "first), never one still open in another account; an assignment past the account's written "
                 "contracts (an expiry, or an exercise past its bought ones, alike) closes nothing more and opens nothing: the other contracts' shares go at the strike with no premium (a Warning: more assignments than writes). Under close timing "
                 "a close takes the average premium of its own account's "
                 "open contracts."),
            Rule(R.CA_OPT_12,
                 "A written option is an obligation of the account that "
                 "wrote it, not property: only that account's buy-back, "
                 "assignment or expiry closes it (a move between two of "
                 "your accounts carries it to the receiving account), and "
                 "a purchase in another account is a contract bought, never "
                 "its closing purchase; a sale past the account's own bought "
                 "contracts writes (a row that does both is two parts, its "
                 "money pro rata). Bought contracts of one series are one pool across "
                 "your taxable accounts, as shares are (CA-ACB-01), and the "
                 "superficial-loss rule reads every account (CA-SL-03). A "
                 "trade the broker marks CLOSE (IB code C, RBC CLOSE "
                 "CONTRACT) never opens a position, in the books or in any "
                 "view: its contracts past the account's own position "
                 "closed one opened before the files, so a marked purchase "
                 "past the written contracts buys no long and a marked "
                 "sale past the bought ones writes nothing; they are "
                 "listed for manual reporting, out of the totals, their "
                 "premium or cost unknown, as an `OPENING <date> <SYMBOL> "
                 "<qty> cost=unknown` line's are (CA-ACB-11; a negative "
                 "<qty> declares contracts written before the data), "
                 "until the write or the purchase is supplied, when the "
                 "premium's timing follows its own date. A row coded C;O "
                 "closes what the account held when its order began and "
                 "opens the rest; begun with nothing to close, it is "
                 "listed whole. On a day with no clock (RBC prints no "
                 "time) the day's own OPEN rows of the other direction "
                 "back a CLOSE row first: the parser puts them ahead of "
                 "it and, where the account's exports do not hold the "
                 "series through its expiry, says that the order rests "
                 "on the day's own rows and names the export to add."),
            Rule(R.CA_OPT_08,
                 "Each assignment's premium goes to its own stock leg: the "
                 "same account and underlying, the delivered quantity "
                 "(contracts x the contract size — a ticker.map MULT line, "
                 "else the size the export states (IB) or a mini's 10 its "
                 "own amount shows, else 100 ASSUMED and noted once per "
                 "option root; one per futures option), priced at the "
                 "strike (read against the price in the books' currency), "
                 "dated up to 3 days before or 7 days after the "
                 "option row. Several assignments at one moment are told "
                 "apart by strike, never by row order; one delivery of "
                 "several assignments' shares (marked, or at their strike) "
                 "is the leg of each, up to its quantity, and each premium "
                 "goes to the shares its own assignment delivered of it. "
                 "Assignments of one kind (written puts, or written calls) "
                 "at one strike on one day are peers. Every other assignment "
                 "(another strike, another kind, an exercise) pairs as "
                 "before, competing with each peer as with any assignment; "
                 "the peers then share what the deliveries have left, in the "
                 "identity order: a delivery at the strike first, then a "
                 "marked one, then one of exactly a peer's quantity, the "
                 "nearest day first, a later day before an earlier one, then "
                 "the day's own order; at a delivery the peers it fits alike "
                 "share it pro rata by contracts (by the quantity each "
                 "delivers), each up to what it still needs, in whole shares "
                 "(the shares rounding down leaves go one each to the largest "
                 "fraction dropped, then to the larger assignment, then to "
                 "the earlier expiry), a delivery another assignment took "
                 "part of going whole to each peer it still covers. Among the "
                 "peers the figures are the same in any order of the day's "
                 "rows, option and share rows alike. Where reading as an "
                 "assignment's delivery every trade of its account at its "
                 "strike from 3 days before to 7 days after it (a marked one "
                 "first, shared among the day's assignments of that strike "
                 "by their shares) gives another figure, the run says both "
                 "and the rows each reading takes; the books keep theirs. An "
                 "option in another currency than the books' is read there "
                 "at its strike in its own currency, and again by the "
                 "converted price; the books' own pairing never takes that "
                 "strike, a trade at it being no proof of a delivery.",
                 cont=True),
            Rule(R.CA_OPT_07,
                 "If the premium's year was already filed, `tjs "
                 "option-boundary` flags the T1-ADJ, until that year's "
                 "lock (re-closed after the amendment) no longer reports "
                 "the premium. A contract this project keeps on close "
                 "timing (option_premium_timing = \"close\", or written "
                 "before option_grant_timing_since) whose write year's "
                 "lock records grant timing or reports the premium is "
                 "flagged ATTENTION: that return already taxed it, and "
                 "the close would tax it again.", cont=True),
            Rule(R.CA_OPT_09,
                 "Exercising a warrant or right is not a disposition: its "
                 "cost and the exercise price paid become the shares' ACB "
                 "(s.49(3)). The parser names the shares on the warrant "
                 "leg (IB `Ex` legs, RBC `Exercise` rows, paired by date); "
                 "IB leaves a leg it cannot pair a disposal at 0 with an "
                 "ATTENTION line, RBC refuses the file.", cont=True),
        ]),
        ("Corporate actions (elections in the account's elections.json)", [
            Rule(R.CA_CORP_01,
                 "Splits and consolidations scale the quantity; the ACB "
                 "is unchanged."),
            Rule(R.CA_CORP_02, "Name changes carry the pool automatically.",
                 cont=True),
            Rule(R.CA_CORP_12,
                 "One split reported by several sources (two brokers, a "
                 ".tt line next to the broker's row) at the same ratio, "
                 "on dates within a week, is ONE event, applied once on "
                 "the earliest date — in the gains, in the shares held on "
                 "a [[distributions]] record date, in a trade executed "
                 "before the split and settling after it (re-denominated "
                 "through the ratio once), and in each account's share of "
                 "the pool; a note says it was booked on two dates. Such a "
                 "trade is taken through it at its own account's copy's "
                 "clock time, where its books hold a copy that day (the "
                 "earliest, where two), else at the kept copy's (the first "
                 "taxable account's by name) in every count of its shares: "
                 "an ATTENTION line names a trade the "
                 "other copies' times read otherwise and the line that "
                 "decides it. A rename or merger stays on a book's own later "
                 "row where that book's own rows trade the old ticker "
                 "between the earliest date and that row's day: the taxable "
                 "books' row dates the event, and a registered or "
                 "affiliated account's own row dates its own exchange, its "
                 "rows of the old ticker before it being the old shares (one "
                 "settling after it stops the run, as in a taxable book)." + _SPLIT_OTHER_READING),
            Rule(R.CA_CORP_13,
                 "A merger whose accounts received different whole-share "
                 "ratios (12 old shares became 12 new, 40 became 42) is "
                 "one event on the symbol-wide pool at the "
                 "holdings-weighted ratio (each account's holdings just "
                 "before it, a move of your own between them counted): "
                 "the pool lands on exactly the "
                 "shares delivered in total, cost unchanged — in the "
                 "gains and in the T1135 cost amounts alike; a note "
                 "names the ratios." + _CA_MERGER_HOLDINGS, cont=True),
            Rule(R.CA_CORP_03,
                 "Mergers: taxable_disposition (old shares sold at FMV; "
                 "new shares cost FMV)"),
            Rule(R.CA_CORP_04,
                 "or rollover_s_85_1_5 (share-for-share; cost carries "
                 "over; where the export pays cash for a fraction and "
                 "gives neither the ratio nor the fraction, or its ratio "
                 "leaves a whole share or more undelivered, the run asks "
                 "for the ratio: new_per_old).", cont=True),
            Rule(R.CA_CORP_05,
                 "Cash in lieu of a fractional share is a sale of the "
                 "fraction for the cash, on the pool's average cost "
                 "(Questrade books it at $0 the same day first); the one "
                 "of a Questrade share exchange or an s.86.1 spin-off is "
                 "received with the whole shares and sold for the cash, "
                 "the spin-off's on its share of the allocated cost. Cash "
                 "paid in one currency, taken back and paid in another is "
                 "one sale, for the cash that stands; cash left paid in two "
                 "currencies is named, and no sale is made of it "
                 "(Questrade's own rows stay).", cont=True),
            Rule(R.CA_CORP_09,
                 "A merger paid wholly in cash (IB \"Merged(Acquisition) "
                 "FOR CAD 30.00 PER SHARE\") is a sale of the shares at "
                 "the cash proceeds;", cont=True),
            Rule(R.CA_CORP_10,
                 "one paying shares AND cash is not modelled: it stops "
                 "the run as an UNSUPPORTED event to enter by hand (.tt "
                 "lines).", cont=True),
            Rule(R.CA_CORP_06,
                 "Spin-offs: rollover_s_86_1 (ACB split between the two "
                 "by the CAD amount you enter, s.86.1(3), booked exactly "
                 "even on a foreign listing, and once in all where the "
                 "parent is held on two listings: shared by the parent "
                 "shares each holds; file the s.86.1 election "
                 "when the parent is a foreign corporation — a Canadian "
                 "parent's tax-deferred spin-off booked this way, a "
                 "butterfly or an s.86 reorganization, has no election "
                 "of the holder's to file)"),
            Rule(R.CA_CORP_07,
                 "or taxable_deemed_dividend (a dividend at FMV, which is "
                 "also the new shares' cost; the parent pays it, so a "
                 "foreign parent's is foreign income, on the T1135 too, "
                 "whatever the new shares' listing; a parent named only "
                 "by a broker's internal code says no country, and the "
                 "dividend is read from the new shares; a fraction the broker "
                 "pays in cash on a row of its own is part of it: income "
                 "at the same FMV, received with the whole shares and "
                 "sold for the cash).", cont=True),
            Rule(R.CA_CORP_14,
                 "A rollover_s_86_1 spin-off distributed after the parent "
                 "was sold reduces the cost of the shares sold: the "
                 "reduction goes to the sales of the original shares, the "
                 "last sold of the closed holding up to the shares the "
                 "distribution was made on (a trim before them keeps its "
                 "gain; with no count stated, the last sale's date), by "
                 "quantity, and their gain rises in the year of the "
                 "sale (a note says a filed return needs an adjustment). "
                 "When one of those sales is a loss, a denied loss or a "
                 "sale of shares with a missing purchase, it stays a "
                 "gain on the distribution date (s.40(3)), with a "
                 "warning to correct that sale by hand."),
            Rule(R.CA_CORP_08,
                 "ignore skips broker noise only; on a real event it "
                 "leaves the books wrong."),
            _sheltered_corp_rule(
                R.CA_CORP_11, _sheltered_elections(s),
                "a registered account (RRSP, RRIF, TFSA, FHSA, RESP, RDSP, "
                "LIRA / LIF ...)", "superficial-loss rule (s.54)",
                "The spun-off shares are acquired on the distribution date, "
                "as under every spin-off election, the fraction paid in "
                "cash with them, sold when the cash is paid: held on day "
                "30, it counts."),
        ]),
        ("Income", [
            Rule(R.CA_INC_01,
                 "Each dividend's issuer country from the export takes "
                 "precedence: CA counts as Canadian, another stated "
                 "country as foreign. Only when that payment has no "
                 "issuer country does its listing decide: a Canadian "
                 "exchange counts as Canadian, all others as foreign."),
            Rule(R.CA_INC_02,
                 "Take the return's line numbers from your slips.",
                 cont=True),
            Rule(R.CA_INC_03,
                 "A payment in lieu of a dividend is ordinary income (no "
                 "gross-up or credit), EXCEPT one on a Canadian "
                 "corporation's share (a Canadian issuer: its ISIN "
                 "country when the export gives one, else a Canadian "
                 "listing; not a trust's unit, CA-INC-07) paid by a "
                 "Canadian dealer (IB's statement names Interactive "
                 "Brokers Canada Inc.; Questrade and RBC Direct are "
                 "Canadian dealers, and their 'IN LIEU OF DIVIDEND' rows "
                 "are payments in lieu): ITA "
                 "s.260(5)/(5.1) deems that a taxable dividend — "
                 "eligible in the estimate, counted in divs-sum, and on "
                 "the dealer's T5 box 24. The slip is authoritative."),
            Rule(R.CA_INC_07,
                 "s.260(5) covers shares only: a payment in lieu on a "
                 "Canadian trust's unit (an ETF, REIT or fund unit) is "
                 "ordinary income. A unit is a trust's by the test that "
                 "dates a trust's distribution (CA-INC-DATE-TRUST): the "
                 "books carry a distribution on it (\"DIST ON\", RBC "
                 "\"Distribution\") from a Canadian issuer that is not a "
                 "split-share or listed corporation. A unit whose payouts "
                 "no export calls distributions (IB calls them dividends) "
                 "cannot be told from a share, so its payment in lieu is "
                 "still deemed a dividend — take it from the dealer's "
                 "slip. Nor is a payment in lieu of a distribution that "
                 "was no taxable dividend deemed one (s.260(5.1)(c)): "
                 "one IB labels \"(Return of Capital)\" (the row's "
                 "`label=return_of_capital`) is ordinary income, with "
                 "no gross-up or credit.", cont=True),
            Rule(R.CA_INC_04,
                 "Centralized-exchange staking rewards are booked as "
                 "income at Canadian-dollar fair value when credited; "
                 "the acquired coins' fair value enters their ACB. The "
                 "export's timestamp is dated in `local_timezone`; "
                 "the run's crypto prices and exchange rates supply "
                 "missing valuations. A later disposal has its own "
                 "gain or loss, separate from reward income."),
            Rule(R.CA_INC_STAKING,
                 "Custodial staking assumption: Coinbase and Kraken "
                 "imports treat rewards as an entitlement net of the "
                 "platform commission. A commission withheld in the "
                 "reward asset reduces received units, income and ACB; "
                 "it is not another disposal or deduction. Coinbase "
                 "uses Subtotal (or quantity times price); Kraken uses "
                 "amount minus fee. A Kraken fee in another asset or "
                 "fiat instead leaves the reward units and their full "
                 "acquisition value intact, reduces booked income (a "
                 "fiat reward's income stays in its own currency, the "
                 "fee converted at the rate the export's USD value "
                 "implies), and "
                 "disposes of a separately paid fee coin where "
                 "applicable. Cash/stablecoin approximations still "
                 "apply (CA-CRYPTO-02). This is a software treatment, "
                 "not a CRA ruling that every commission reduces gross "
                 "income. Source balances establish the credit, not "
                 "legal entitlement: check the applicable contract and "
                 "tax treatment. Gross income plus a separate expense "
                 "is not modeled and can have different AMT effects. "
                 "Do not deduct a netted commission again."),
            Rule(R.CA_INC_05,
                 "Dividends are booked gross; withholding tax is its own "
                 "TAX row."),
            Rule(R.CA_INC_06,
                 "A capital-gains dividend (T5 box 18, line 17400: a split-share "
                 "or mutual-fund corporation's, ITA s.130.1(4)/s.131(1)) is a "
                 "capital gain, not a dividend. No export labels it, so the books "
                 "carry it as a dividend; list it in taxjson.toml's "
                 "[[capital_gains_dividends]] (symbol — a bare root covers only "
                 "its Canadian listings, never a preferred series or a foreign "
                 "listing —, the year of its tax date or its pay date, amount or "
                 "`all`) and divs-sum shows it apart while the estimate taxes it "
                 "as a capital gain (50% inclusion, no gross-up or credit) and "
                 "`tjs carryover` adds it to its year's net capital gain or loss. "
                 "Each account's .sum keeps the broker's gross dividend with an "
                 "`of which T5 box 18` line under it, and `tjs sum` shows it in "
                 "its CG-DIV column, out of DIVIDEND (the two add to the gross): "
                 "one split, one figure in every view. ACB is unchanged."),
            Rule(R.CA_SLIP_01,
                 "`tjs slip-audit` compares each T5 and T3 slip with "
                 "the books' income of its account, box by box: T5 24/10 "
                 "and T3 49/23 with a Canadian issuer's dividends and "
                 "payments in lieu, T5 18 with [[capital_gains_dividends]] "
                 "(CA-INC-06), T5 15 and T3 24/25 with a foreign issuer's "
                 "(a depositary receipt's — a CDR — included), "
                 "T5 16 and T3 33/34 with the tax withheld, T3 42 with the "
                 "return of capital (roc-sum: a broker's ROC row, a .tt "
                 "ADJUST with no type or type=roc, a negative "
                 "[[distributions]] factor — never an ACB raise, a "
                 "reinvested [[distributions]] entry or an RBC notional "
                 "distribution (CA-DIST-01, CA-DIST-02), nor a spin-off's "
                 "parent cost reduction (CA-CORP-05)), T5 13 with the "
                 "interest received (interest under 50 is no gap only "
                 "when the payer's T5 shows no other box and its other "
                 "T5 income in the books leaves it under 50 in all: no "
                 "T5 is issued then). A T3's split of a trust's "
                 "distribution (boxes "
                 "21, 25, 26, 49) is applied to the one dividend the books "
                 "carry for it, grossed up by the foreign tax the trust "
                 "withheld (box 34) and without a return of capital it "
                 "holds; a trust's box 21 is never a box-18 dividend. "
                 "Income counts in its tax year: a Canadian "
                 "trust's distribution by its record date "
                 "(CA-INC-DATE-TRUST), so a January payment can be on last "
                 "year's T3, and a .tt return of capital with no record= "
                 "dated in January for a December-record distribution is "
                 "named, not netted into this year's slip; IB's rows have "
                 "no record date."),
            Rule(R.CA_SLIP_02,
                 "The books convert each foreign payment at the Bank of "
                 "Canada rate of its date (CA-FX-01); the audit also shows "
                 "the payments at the year's average rate (the mean of the "
                 "Bank's daily rates of the year) and names the one a CAD "
                 "slip's figure is closer to; a slip in another currency "
                 "is compared in that currency, the CAD tolerance "
                 "converted at the year's average rate. IB's dividends report of "
                 "an account whose base currency is not CAD is converted "
                 "payment by payment at the Bank of Canada rate of its pay "
                 "date (a Canadian slip is in CAD; the year's average is "
                 "shown too); with no rate it is not compared.", cont=True),
            Rule(R.CA_SLIP_03,
                 "The slip is authoritative (CA-INC-02): the audit changes "
                 "no figure. It lists the [[capital_gains_dividends]] "
                 "entries and the .tt `ADJUST ... type=roc` lines (with a "
                 "negative DIVIDEND line when the dividend row holds the "
                 "return of capital) that bring the books to the slips; "
                 "where the books hold part of a payment's return of "
                 "capital, only the rest. A typed T3 dates no return of "
                 "capital: its box 42 goes on the year's last "
                 "distribution, or, when units were sold between the "
                 "year's first distribution and its last, over the "
                 "year's distributions in proportion to each one's "
                 "amount (its date decides the ACB of the units sold, "
                 "CA-INC-DATE-ROC-TRUST), with a note asking for the "
                 "fund's breakdown of each distribution.",
                 cont=True),
            Rule(R.CA_SLIP_04,
                 "A slip downloaded from CRA My Account (`slip-audit "
                 "--import-cra`) is the copy the CRA holds: it is placed "
                 "in the account, broker account and fund whose payments "
                 "in the books it matches (never guessed: an unmatched or "
                 "ambiguous slip is listed — a T5 none of whose broker's "
                 "accounts has its kind of income, a T3 two holdings "
                 "match equally by amount or by name). A T5's broker is the one "
                 "whose whole name its issuer carries, or whose carrying "
                 "dealer it names (a shipped issuer list, "
                 "taxjson/data/slip_issuers.toml: CI Investment Services "
                 "issues Webull Canada's slips); it is placed only in a "
                 "broker account of that broker the books hold (one with "
                 "no income rows in the books only when none of the "
                 "broker's accounts has any; two such cannot be told "
                 "apart). Where IB's dividends report covers the same broker account the CRA slip's "
                 "boxes are compared and the report keeps only its "
                 "payments — as it does beside a slip typed for that "
                 "broker account with a box the report covers. Each slip "
                 "counts once: a PDF holding two slips is read as two, a "
                 "slip read twice (a second download, a file named with "
                 "its folder) is kept once (two of equal figures whose "
                 "pages name different recipient accounts are two), and "
                 "an amended slip replaces "
                 "the original of the same issuer, account, fund, broker "
                 "account and currency (in the import or already in slips.toml) "
                 "or, with no original there, the earlier amended slip; "
                 "where that cannot be told none is imported.",
                 cont=True),
        ]),
        ("Crypto", [
            Rule(R.CA_CRYPTO_01,
                 "Each coin is its own property. A coin-for-coin trade is "
                 "a sale of one and a purchase of the other at fair "
                 "value. Kraken's wallet suffixes (DOT.S and the "
                 ".M/.F/.B/.P/.HOLD suffixes) and its bonded-staking codes "
                 "(<COIN><two-digit lock period>.S, e.g. DOT28.S, when the "
                 "coin itself is in the same export; otherwise noted with "
                 "the line to add) name the same coin as the bare code, "
                 "so a 1:1 swap between them is not a sale. Kraken's "
                 "legacy codes (XXBT, XETH, XDG ...) are the common "
                 "tickers (market data, taxjson/data/markets.toml). "
                 "Any other code is a coin of its own unless the "
                 "project's ticker.map folds it with a `GLOBAL CODE COIN` "
                 "line between bare codes, which the Coinbase and Kraken "
                 "parsers apply before they read a row (a staked or "
                 "wrapped code such as ETH2 — taxjson ships no such fold; "
                 "a 1:1 swap between ETH and ETH2 without it is a sale, "
                 "noted once with the line to add)."),
            Rule(R.CA_CRYPTO_10,
                 "So is Coinbase's ETH2 (its staked ETH) under `GLOBAL "
                 "ETH2 ETH`: it is booked as ETH, and a \"Converted ETH "
                 "to ETH2\" row is not a sale (unequal quantities stop "
                 "the parse).", cont=True),
            Rule(R.CA_CRYPTO_11,
                 "A Kraken dust sweep (several coins converted at once "
                 "into one receipt) is a sale of each coin: the receipt "
                 "is split over them by the export's amountusd, or "
                 "equally when the export has none (the parse says "
                 "which; a US-dollar leg with no amountusd is its own "
                 "amount). A fiat leg of a sweep (CAD) is cash, not a "
                 "sale: its share of the receipt is a currency "
                 "conversion. A coin leg under 1e-09 units (the books' "
                 "zero; Kraken writes amounts to ten decimals) is left "
                 "out only when its value is negligible too: its own "
                 "amountusd (when the export has one) and the share of "
                 "the other side it would take are each at most 0.01 USD "
                 "(a one-for-one trade: both sides at most 0.01 USD). It "
                 "is then the disposition (or acquisition) of a "
                 "negligible amount: its share of the receipt goes to "
                 "the sweep's other legs by amountusd, and spent coins "
                 "stay in the holdings as a residue (CA-CRYPTO-09); when "
                 "every coin leg is that small no sale is booked. The "
                 "parse names each such leg (coin, amount — a received "
                 "leg net of its fee — and USD value) once per trade. A "
                 "leg that small worth more, or whose value is unknown, "
                 "is refused with the file, the masked refid, the coin "
                 "and the date, never dropped; so is a spend or receive "
                 "row of amount 0. A Kraken coin fee or reward under "
                 "1e-09 units is left out only when its feeusd/amountusd "
                 "is missing or at most 0.01 USD, else refused.",
                 cont=True),
            Rule(R.CA_CRYPTO_RENAME,
                 "A ticker change of a coin (the same token, which an "
                 "exchange now lists under a new code) is declared like a "
                 "security's: a .tt line `RENAME YYYY-MM-DD OLD NEW` in a "
                 "crypto account's .tt file. It carries the pool and its ACB (CA-CRYPTO-01: each coin is its own property) "
                 "from OLD to NEW on that date: no disposition. A RENAME "
                 "applies only to accounts of its declaring account's "
                 "kind — a crypto account's to the crypto accounts, a "
                 "securities account's to the securities accounts "
                 "(CA-ACB-RENAME): a security's ticker change never moves a "
                 "coin, nor a coin's a security. A swap into a different "
                 "token (a migration to a new chain, a redenomination) "
                 "is not a ticker change: book it as the trade it is."),
            Rule(R.CA_CRYPTO_09,
                 "Any amount of a coin is property: a residue left after a "
                 "sale, however small, stays in the holdings with its "
                 "share of the cost (only arithmetic noise, under a "
                 "hundred-billionth of the position, counts as zero). A "
                 "share position under a millionth of a share counts as "
                 "zero.", cont=True),
            Rule(R.CA_CRYPTO_02,
                 "USD stablecoins (" + _stable_text() + "), on "
                 "Kraken and Coinbase alike, are treated as US-dollar "
                 "cash, an approximation (their own gain or loss, a de-peg, is not computed; a "
                 "fill more than 2% off 1.00 USD is warned about. A fill valued in another "
                 "currency (CAD, EUR, ...) is first turned into US dollars through the day's "
                 "rates from the run's rates file, the conversion stage's own; a fill with no "
                 "rate for its day is said to be unchecked). A Coinbase Convert with a stablecoin "
                 "side is a sale or purchase of the coin at what the stablecoins in the row's "
                 "Notes were worth: received, after the fee; spent, the fee included. The row's "
                 "Subtotal, or the Subtotal with the fee taken off or added, is that amount where "
                 "the quantity, at 1.00 USD each, and the row's own price both tell it; if not, "
                 "the row is named, the coin sold at the Subtotal less the fee or bought with it "
                 "added. A Convert's side in a currency (CAD, USD) is that money, never a coin: a "
                 "coin against it is sold or bought for the amount in the Notes (where that is "
                 "not an amount the row gives, the row is named and keeps its own figure), and a "
                 "stablecoin or another currency against it is a currency conversion."),
            Rule(R.CA_CRYPTO_03,
                 "A Kraken fee paid in a coin is a sale of that coin: on a move of coins (a "
                 "withdrawal, a deposit, a transfer to another Kraken user or a Hybrid Earn "
                 "withdrawal), on a fiat deposit or withdrawal, on a 1:1 swap between two codes "
                 "of one coin, or a staking fee paid in another coin. A negative fee (coins given "
                 "back) is refused, naming the row. A commission withheld in the reward asset is "
                 "already netted from the acquisition, not another sale (CA-INC-STAKING)."),
            Rule(R.CA_CRYPTO_04,
                 "A trade fee taken in a coin reduces the coins bought or "
                 "adds to the coins sold.", cont=True),
            Rule(R.CA_CRYPTO_05, _CA_GIFT_SCOPE),
            Rule(R.CA_CRYPTO_06,
                 "A send that arrives on another of your exchanges (or the "
                 "same exchange in another crypto account) from 10 minutes "
                 "before it (exchange clocks disagree) to 3 days after it, "
                 "with 90% to 100% of the coins sent — also as two deposits, "
                 "or two sends landing as one deposit — is treated as your "
                 "own move. Sends and arrivals are paired to pair the most "
                 "sends, then lose the fewest coins, then the closest in "
                 "time." + _CRYPTO_MATCH_LIMIT + " A Kraken Hybrid Earn withdrawal is never paired (the "
                 "coins stay on Kraken: your own, decided automatically). A "
                 "saved gift or payment for a send that pairs is not booked "
                 "and is warned about (`run --strict` stops) until you "
                 "confirm it as `self` or unpair it (`--unpair`). When fewer "
                 "coins arrive and the sending "
                 "exchange states no fee (a Coinbase Send hides the "
                 "network fee in the quantity), the coins that did not "
                 "arrive paid the network fee: a sale of them at fair "
                 "value, written to crypto_sends.tt, as a Kraken "
                 "withdrawal fee is (CA-CRYPTO-03; a stablecoin's is cash, "
                 "CA-CRYPTO-02);",
                 cont=True),
            Rule(R.CA_CRYPTO_07,
                 "for every other send, `tjs crypto-sends` records "
                 "whether it was your own wallet, a gift or a payment, and "
                 "writes a sale at fair value for each gift or payment to "
                 "crypto_sends.tt: the exchange's price when the row has "
                 "one, otherwise the Yahoo daily close (of `<COIN>-USD`, "
                 "or of the id the project's ticker.map CRYPTO line "
                 "names; there are no built-in coin ids) times the Bank of "
                 "Canada rate of the send date, or a price you give "
                 "(`--price`, finite and at least 0.00000001; a network fee "
                 "takes one too). A sale that cannot be priced is not "
                 "booked: it is warned about and `run --strict` stops. "
                 "When sends.json cannot be read, a crypto_sends.tt "
                 "written from earlier decisions is not booked: `tjs "
                 "run` stops until it is fixed.",
                 cont=True),
            Rule(R.CA_CRYPTO_08,
                 "A gift or payment of a stablecoin is not written as a "
                 "sale (stablecoins are cash in the books). It is a "
                 "currency disposition: the value at the send date's Bank "
                 "of Canada rate minus the average cost of the US-dollar "
                 "and stablecoin pool (US dollars and stablecoins sent to "
                 "your own wallet stay in it, with their cost; a later "
                 "arrival of the same coin is taken as those coins "
                 "returning, unless you decide it new money). A loss is "
                 "treated as superficial "
                 "— the whole loss excluded, a conservative reading of "
                 "the pro-rata rule — when US dollars or stablecoins were "
                 "acquired within 30 days and are still held."),
        ]),
        ("Reports", [
            Rule(R.CA_RPT_01,
                 "`tjs t1135`: Form T1135 is required when the total "
                 "cost of specified foreign property in taxable accounts "
                 "exceeds $100,000 at any time in the year. The holdings "
                 "are walked on the project's tax_date basis (settle "
                 "dates by default: a Dec 31 sale that settles in January "
                 "is still held at year end), rows at one moment in the "
                 "gains engine's order."),
            Rule(R.CA_RPT_13,
                 "Below $250,000 at every time in the year the simplified "
                 "method (Part A) is available; at $250,000 or more the "
                 "detailed method (Part B) is required.", cont=True),
            *_ca_t1135_country(),
            Rule(R.CA_RPT_15,
                 "The test covers these books only: specified foreign "
                 "property held outside them (a foreign bank account, "
                 "cash held elsewhere, shares held elsewhere) adds to the "
                 "same $100,000 (the cash an account in them holds "
                 "outside Canada is counted: CA-RPT-20), "
                 "so the report, its JSON (scope) and the checklist say "
                 "\"on these books\".", cont=True),
            Rule(R.CA_RPT_17,
                 "Filing position (taxjson's): an option listed in the "
                 "United States on a Canadian issuer whose US and "
                 "Canadian listings are one pooled security (a TOBASE "
                 "line, tobase.map's included, booking the pair under "
                 "the Canadian listing) follows the pooled listing: it "
                 "is booked under the Canadian listing's option code and "
                 "is not counted as specified foreign property. The "
                 "reasoning: a property that confers a right to acquire "
                 "another property is specified foreign property when "
                 "that other property is (s.233.3(1)), and the shares of "
                 "a corporation resident in Canada are not; the "
                 "contract's US listing and clearing are not read as "
                 "making it property held outside Canada. CRA's T1135 "
                 "guidance does not address listed options. In an account "
                 "whose custodian is outside Canada the option is counted "
                 "as the shares are (CA-RPT-02): the custodian, not the "
                 "listing, puts it there. A pair "
                 "booked under its US line (an issuer the master knows "
                 "is domiciled outside Canada) keeps its options "
                 "foreign, and a `T1135 SYMBOL COUNTRY` line in "
                 "ticker.map sets another country for a contract."),
            Rule(R.CA_RPT_12,
                 "A property's cost amount is its adjusted cost base as "
                 "the gains engine computes it, day by day over the full "
                 "history: a superficial loss denied in any year is added "
                 "to the replacement's cost (s.53(1)(f)), an option's "
                 "premium follows the shares on exercise or assignment "
                 "(s.49(3) for a call, s.49(3.1) for a put), a merger's "
                 "per-account ratios are folded as the engine folds them "
                 "(CA-CORP-13), a coin held below a millionth of a unit "
                 "is property with its cost amount (the share tolerance "
                 "does not apply to it), and a futures contract has no "
                 "cost amount of its own (nothing is paid to open one: "
                 "neither its notional nor its margin is a cost), only a "
                 "superficial loss denied on it and added to the "
                 "replacement contract's cost (s.53(1)(f)), which makes "
                 "it a property row. A property held at a known zero cost (free "
                 "shares) is still a property row, and a cost unknown "
                 "while the property was held (an opening of unknown "
                 "cost) leaves its maximum cost for the year unknown, "
                 "after a sale too."),
            Rule(R.CA_RPT_14,
                 "A property row's INCOME is the year's income from the "
                 "property, the form's income column: its dividends and "
                 "payments in lieu, each dated as the return dates it (a "
                 "dividend in the year it is paid, never by its "
                 "settlement date; a Canadian trust's distribution by "
                 "its record date), gross: dividend compensation PAID on "
                 "a short of the security (a negative payment in lieu "
                 "while it was held short in the 31 days to the "
                 "payment) is an expense of the short sale, never a "
                 "reduction of the income the property earned; a "
                 "reversal of a payment received still nets it — and "
                 "the interest the books tie to it "
                 "— an INTEREST row naming its symbol, such as a foreign "
                 "bond's coupon (indebtedness owed by a non-resident, "
                 "category 3) — dated when paid and signed as booked. "
                 "Interest on an account's cash names no property: where "
                 "the account's cash is a row (CA-RPT-20), the interest "
                 "credited on it (an INTEREST row naming no symbol, in "
                 "the currency it was paid in) is the income of that "
                 "currency's cash row, dated when paid, and interest "
                 "charged on a debit balance is a debt's, in no row; "
                 "where it is not, the interest is in no row. A USD "
                 "stablecoin's reward in an account whose cash is a row "
                 "is that row's income."),
            _ca_t1135_rows(),
            Rule(R.CA_RPT_18,
                 "Each property row carries the form's category (1 funds "
                 "held outside Canada, 2 shares of non-resident "
                 "corporations, 3 indebtedness owed by non-residents, 4 "
                 "interests in non-resident trusts, 5 real property "
                 "outside Canada, 6 other property). It is taken from the "
                 "instrument: 1 for an account's cash held outside "
                 "Canada (CA-RPT-20), 6 for an option, a futures contract, "
                 "crypto or a Canadian issuer's shares held with a "
                 "custodian outside Canada, 2 for any other listed "
                 "security. A security "
                 "the interlisted master records as units or a fund is "
                 "left without one and named, for the user to set. A "
                 "`T1135 SYMBOL COUNTRY CATEGORY` line in ticker.map sets "
                 "it (1 to 6, with a foreign country) and follows its "
                 "symbol through a rename, as its country does."),
            Rule(R.CA_RPT_20,
                 "Funds held outside Canada are specified foreign "
                 "property whatever their currency (category 1). The "
                 "books count the cash a taxable account holds outside "
                 "Canada: a crypto account's (`crypto = true`; country "
                 "CRYPTO, to check where held, unless its "
                 "`custodian_country` gives one, Canada making it not "
                 "foreign property) and an account's whose "
                 "`custodian_country` is outside Canada (that country). "
                 "Each currency of such an account is a row, at its cost "
                 "amount at the end of each day: a foreign currency's "
                 "units times the FX-on-cash ledger v2's pooled average "
                 "cost of the currency (CA-FX-07; US dollars and USD "
                 "stablecoins one currency, CA-CRYPTO-02), Canadian "
                 "dollars at their amount where the books give the "
                 "balance (an opening, a `CASHOPEN` line or a statement "
                 "balance on or before the year's start, and each "
                 "statement balance of the year reconciled, one on or "
                 "after the year's last flow). The days are on the "
                 "project's tax_date basis, as the securities': with "
                 "tax_date = \"trade\" the cash a purchase pays leaves, "
                 "and a sale's proceeds come in, on its trade date "
                 "(money coming in at its own cost, money going out at "
                 "the average cost of what is held). A day's fall in "
                 "the cash is taken before that day's trades and a rise "
                 "after them, so money that paid for a property, or "
                 "that a sale brought in, is not counted twice. Where the "
                 "ledger refuses or cannot run, the row's cost is "
                 "unknown and the total is not settled: the report says "
                 "so and the checklist's t1135 step stays open. Such a "
                 "cost proves no filing: FILING REQUIRED is said only "
                 "where the costs the books do state are over $100,000 "
                 "(a deposit whose cost nothing gives at no cost, units a "
                 "statement says the account does not hold left out), "
                 "and the detailed method where they reach $250,000; an "
                 "account whose cash a refusal reaches no row of (the "
                 "ledger stopped before it walked it) is named, its "
                 "cash unknown, the total not settled either. Where "
                 "the books give no Canadian-dollar balance, the "
                 "account's cash is named as not counted, for the user "
                 "to add by hand. Cash at a broker in Canada is not "
                 "foreign property and is not counted. Cash moving "
                 "between two of your own accounts at the year end (it "
                 "left one in the year and arrives in the other after "
                 "it) is still yours: when every account it moves "
                 "between is counted, under one country, it is that "
                 "country's cash, in the sending account's row from the "
                 "day it left, at the ledger's pooled average cost of each "
                 "day, as the accounts' own is; when only some are, "
                 "the books do not tell where it was held, so it is "
                 "named, unknown, and the total is not settled, as it is "
                 "when the books have no arrival for it. Each departure "
                 "joins its own row from its own day, and the arrivals "
                 "take what left first, so only those that cover it "
                 "decide the country. With tax_date = \"trade\" the "
                 "dates are trade dates: a departure traded in the year "
                 "and settled after it is in transit, an arrival traded "
                 "in the year and settled after it is in the receiving "
                 "account's row and no longer in transit. Cash "
                 "moving between them on days inside the year is held the "
                 "same way for those days, its cost in the at-any-time "
                 "maximum; when only some are counted it is named and "
                 "left out of the maximum, and the total stays settled, "
                 "as no year-end cost depends on it. The base currency's "
                 "own moves are in neither account's balance while they "
                 "move: they are named and not counted, and the total "
                 "stays settled, as their cost is their amount."),
            Rule(R.CA_RPT_16,
                 "`tjs stats` (and `tjs win-rates`, the same "
                 "trades per ticker, account or month) is a view, not a "
                 "filing number: its "
                 "win/lose statistics count each closed trade's economic "
                 "P/L before any superficial-loss denial (the denied total "
                 "on its own line): a denied loss counts once, in the loss "
                 "sale's P/L, and the replacement's sale counts without "
                 "the s.53(1)(f) addition the denial put in its ACB. It "
                 "covers the taxable accounts unless a "
                 "registered account is named. A written option is one "
                 "trade from write to close whatever the premium timing; "
                 "an assigned one keeps its premium as the option's P/L, "
                 "which the view takes back out of the shares the s.49(3) "
                 "/ (3.1) fold put it in (a put's: out of every later "
                 "sale of the s.47 pool those shares joined, in any of "
                 "its accounts, by the part of the pool sold). A return "
                 "of capital beyond the ACB (the s.40(3) deemed gain, "
                 "not a trade) takes the premium and the s.53(1)(f) "
                 "additions the ACB held first: a later sale no longer "
                 "carries them."),
            Rule(R.CA_RPT_03,
                 "`tjs estimate`: federal and provincial tax (ON, BC, "
                 "AB) with AMT on top of your other income, for planning "
                 "only. Its realized capital gain is the RETURN row's "
                 "gain (`tjs sum`), the per-disposition cents you "
                 "file.", keys=("province",)),
            Rule(R.CA_RPT_04,
                 "Canadian dividends (a Canadian issuer: its CA ISIN when "
                 "the export gives one, else a Canadian listing) are "
                 f"treated as eligible ({_pct(_te().CA_ELIGIBLE_GROSSUP - 1)} "
                 "gross-up and credit; a capital-gains dividend in "
                 "[[capital_gains_dividends]] as a capital gain; "
                 "eligible dividend compensation paid on a short, a "
                 "Canadian dealer's negative payment in lieu, offsets "
                 "them only down to zero, s.82(1)(a.1), the excess not "
                 "deducted),",
                 cont=True),
            Rule(R.CA_RPT_05,
                 f"foreign dividends as ordinary income with withholding "
                 f"credited up to {_pct(_te().CA_FOREIGN_WITHHOLDING)};",
                 cont=True),
            Rule(R.CA_RPT_06, "interest is left out.", cont=True),
            Rule(R.CA_EST_TRUST,
                 "A Canadian trust's distribution (an ETF, REIT or fund "
                 "unit's T3 income) is counted with the eligible "
                 "dividends too: the export does not give the T3 split "
                 "(box 49 eligible dividends, box 26 other income, box "
                 "21 capital gains, box 42 return of capital), so the "
                 "estimate is close for an equity fund that flows out "
                 "eligible dividends and off for a REIT or bond fund — "
                 "the T3 decides.", cont=True),
            Rule(R.CA_EST_LOSSES,
                 "Net capital losses carried forward (--other-losses, "
                 f"full dollars) are netted against the year's gains "
                 f"before the {_pct(_te().CA_INCLUSION)} inclusion and used only up to them "
                 "(s.111(1)(b)); the rest is shown as unused. " + _OWN_CLAIM + "They are deducted below net income (line 25300), so the "
                 "net-income tests (the BPA phase-down) still see the "
                 "gain."),
            Rule(R.CA_EST_DEDUCT,
                 "--deductions (lines 20700-23500 the AMT allows in "
                 "full: RRSP, FHSA, RPP ...) and --carrying-charges "
                 "(line 22100) lower net and taxable income, other "
                 "income first, never below zero; the AMT base takes the "
                 "deductions in full and the carrying charges at "
                 f"{_pct(_te().CA_AMT_CARRYING_CHARGE_ALLOWANCE)}."),
            Rule(R.CA_EST_BPA,
                 "The federal basic personal amount phases down on net "
                 "income from the enhanced amount to the minimum between "
                 "the starts of the 29% and 33% brackets; it is the only "
                 "non-refundable credit modelled.", cont=True),
            Rule(R.CA_EST_PROV,
                 "Provinces: Ontario (with its surtax and the Ontario "
                 "Health Premium, added after every credit), British "
                 "Columbia and Alberta. Quebec and the other provinces "
                 "are refused (no Quebec abatement, no low-income "
                 "reductions)."),
            Rule(R.CA_EST_FTC,
                 f"Foreign withholding counts up to "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} of the "
                 f"foreign dividends of the security it was withheld "
                 f"on (s.126(7) non-business-income tax leaves out "
                 f"what s.20(11) makes deductible: the tax on income "
                 f"from a property above "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} of that "
                 f"property's income), so excess withholding on one "
                 f"security takes no room from another's dividends; a "
                 f"security's dividends and withholding are summed "
                 f"across the taxable accounts that hold it, a "
                 f"spin-off's deemed dividend with them (the books' TAX "
                 f"rows, paired with the dividends by symbol; for an "
                 f"account whose books carry none in the year, "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} assumed on its "
                 "foreign dividends but not on a taxable spin-off's "
                 "deemed dividend, which is paid in shares; the "
                 "estimate says which part is assumed). A TAX row the "
                 "books cannot pair (no symbol, or one with no foreign "
                 "dividend in the year) counts up to "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} of its "
                 "account's foreign cash dividends that none of its "
                 "TAX rows names, within each security's "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} that the "
                 "withholding paired with it (in any account) leaves, "
                 "and the estimate says so. The "
                 "federal credit (form T2209, s.126(1)) is the lesser "
                 "of it and basic federal tax (line 42900 plus the "
                 "dividend tax credit) times the foreign dividends over "
                 "net income less line 25300 (at most 1), and at most "
                 "line 42900; the rest is credited against provincial "
                 "tax (form T2036), up to the provincial tax otherwise "
                 "payable (Ontario and Alberta: before their dividend "
                 "tax credit) times the same share and the provincial "
                 "tax itself. All foreign dividends count as one "
                 "country's. In a year the minimum tax applies, form "
                 "T2036 starts Ontario's and Alberta's credit from the "
                 "special foreign tax credit (T691 Part 4) instead of "
                 "the regular federal one, Alberta's tax otherwise "
                 "payable includes its additional tax for minimum tax "
                 "purposes, and every province takes the credit off its "
                 "tax with that additional tax (British Columbia's still "
                 "starts from the regular federal credit). The foreign "
                 "tax that neither credit takes (in a minimum-tax year, "
                 "the special credit and that year's provincial one) "
                 "and the withholding above "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} of a "
                 "security's dividends are not "
                 "deducted: the estimate names them (the securities "
                 "with the most above the limit first) as possibly "
                 "deductible on line 23200 (s.20(12), s.20(11)); a "
                 "deduction you claim goes in [estimate] deductions.",
                 cont=True),
            Rule(R.CA_EST_AMT,
                 f"The AMT check (post-2024 rules): "
                 f"{_pct(_te().CA_AMT_RATE)} over an "
                 "exemption at the start of the 29% bracket, on gains at "
                 f"100% (the claimable carryforward at "
                 f"{_pct(_te().CA_AMT_LOSS_ALLOWANCE)}), dividends at "
                 "their actual amount with no credit, the other income, "
                 f"the BPA credit at {_pct(_te().CA_AMT_CREDIT_ALLOWANCE)} "
                 "and the special foreign tax credit (s.127.54): the "
                 "greater of the regular federal credit and the lesser "
                 "of 2/3 of the foreign tax and "
                 f"{_pct(_te().CA_AMT_SFTC_RATE)} of the foreign "
                 "dividends; the provincial share is the province's "
                 "factor of a federal figure its form names: Ontario's "
                 "of the federal excess (its surtax recomputed on it), "
                 "Alberta's of the minimum amount over basic federal "
                 "tax before either foreign tax credit (AB428 line 67), "
                 "British Columbia's of the additional tax of "
                 "s.120.2(3) (T691 Part 7 line 14, BC428 line 69); the "
                 "change in the provincial foreign tax credit (form "
                 "T2036) is part of the top-up. The estimate is "
                 "incremental, so "
                 "the top-up it counts against the investment income is "
                 "the full return's top-up less the one the other "
                 "income alone owes (its carrying charges and "
                 "deductions too)."),
            Rule(R.CA_EST_VINTAGE,
                 "Rates, brackets and credits are the tax year's own "
                 "table; a year with none uses the newest earlier table "
                 "and a year before the earliest uses the earliest (the "
                 "printed vintage and a note say so — for such an early "
                 "year the AMT shown is the post-2024 regime, which did "
                 "not apply then)."),
            *_ca_estimate_tables(),
            Rule(R.CA_AMT_01,
                 "`tjs amt [YEAR]`: the year's minimum tax line by "
                 "line (ITA s.127.5-127.55, form T691) — regular tax, the "
                 "adjusted taxable income (s.127.52) item by item, the "
                 "basic exemption (s.127.53), the rate (s.127.51), the "
                 "basic minimum tax credit (s.127.531) and the special "
                 "foreign tax credit (s.127.54), whether it binds, the "
                 "provincial AMT and the carryover. Every figure is the "
                 "estimate's own, so the two agree to the cent; an "
                 "earlier closed year prints what its close-year lock "
                 "recorded."),
            Rule(R.CA_AMT_02,
                 "A year whose federal minimum tax exceeds its regular "
                 "federal tax creates a minimum tax carryover equal to "
                 "its additional tax (s.120.2(3), T691 Part 7 line 14): "
                 "the minimum amount less basic federal tax and less the "
                 "special foreign tax credit above the regular one times "
                 "the foreign taxes of s.127.54(1) (2/3 of the "
                 "non-business tax) over the foreign tax paid. It is the "
                 "excess itself when the special credit is the regular "
                 "one, and more when it is above it, since the excess "
                 "takes that credit off in full. The provincial AMT is "
                 "not part of it.", cont=True),
            Rule(R.CA_AMT_03,
                 "A carryover can be applied only in the 7 years after "
                 "the year it arose (s.120.2): an older one is dropped "
                 "with a note, and one dated the project year or later is "
                 "refused.", cont=True),
            Rule(R.CA_AMT_04,
                 "The carryovers still open are recovered oldest year "
                 "first, up to basic federal tax before the foreign tax "
                 "credit (s.126) less the minimum amount of s.127.51 "
                 "(s.120.2(1)(b)) — nothing in a year AMT binds — on "
                 "federal Schedule 1 line 40427, before the foreign tax "
                 "credit, which the lower tax then limits. The limit is "
                 "a ceiling: the claim stops where tax stops falling, "
                 "and the rest stays open, except an origin in its last "
                 "usable year, claimed up to the limit.",
                 cont=True),
            Rule(R.CA_AMT_05,
                 "The province's share is the federal amount recovered "
                 "times the province's minimum-tax factor (the one "
                 "applied to the federal excess), deducted from basic "
                 "provincial tax before Ontario's surtax; the estimate "
                 "and `amt` show that share (the provincial form's "
                 "carryover line) and the surtax it saves apart. Line "
                 "40427 is the nominal amount recovered; the foreign "
                 "tax credit the lower tax limits is shown apart, so "
                 "the tax falls by the credits less it.",
                 cont=True),
            Rule(R.CA_AMT_06,
                 "The estimate is incremental, so it counts against the "
                 "investment income only the change in recovery it "
                 "causes (the full return's recovery minus what the "
                 "other income alone would recover); instalments use "
                 "the full return's recovery.", cont=True),
            Rule(R.CA_AMT_07,
                 "What carries to the next year is each origin's "
                 "unrecovered amount still inside its 7 years plus the "
                 "year's own additional tax (CA-AMT-02).", cont=True),
            Rule(R.CA_AMT_08,
                 "The carryover by year of origin is read from "
                 "[estimate] amt_carryover = { YEAR = AMOUNT } (from the "
                 "notice of assessment or T691); else from the latest "
                 "close-year lock before the project year (filed/<year>."
                 "json or prior_year_record). The estimate and `amt` say "
                 "which.", keys=("[estimate] amt_carryover",
                                 "prior_year_record")),
            Rule(R.CA_RPT_10,
                 "`tjs carryover`: the net-capital-loss ledger in 100% "
                 "amounts (the inclusion rate is applied on the return); a "
                 "loss carries forward with no time limit and back up to 3 "
                 "years (form T1A). Every year is recomputed with the "
                 "project's own settings (option timing, tax_date, income "
                 "dating), the project year's net taken from the RETURN "
                 "row of `tjs sum` (each Schedule 3 row's cents, as "
                 "filed); a year before the project year that has a "
                 "close-year lock (filed/<year>.json or prior_year_record) "
                 "takes the lock's FILED gain instead — the total filed "
                 "with another tool, else the RETURN row it recorded, "
                 "else the Schedule 3 gain lines — and "
                 "a locked later year is compared with it. A year after "
                 "the project year is partial: no carry-back is offered "
                 "and the carryforward stops at the project year."),
            Rule(R.CA_CARRY_01,
                 "`tjs close-year` records in filed/<year>.json the "
                 "year's carry-forwards, from the same estimate: the net "
                 "capital loss carried in, created (the year's net loss), "
                 "applied (up to the year's gains, or its own "
                 "[carryover] claimed entry when less), carried back (the "
                 "part [carryover] claimed under the 3 earlier years "
                 "takes from this year's loss, a T1A carry-back, as "
                 "`tjs carryover` folds it, at most the year's "
                 "loss) and carried out (100% amounts), who met how much of each claim (`claims_met`: CA-CARRY-04); with "
                 "--filed-dispositions (Canada) the net capital loss is "
                 "the filed return's: the filed gain stands in for the "
                 "books' dispositions (that year's sales only: a row "
                 "dated in another year is refused, naming it, before "
                 "anything is written, as is one a replaced lock "
                 "recorded), and the carry-back is `tjs carryover`'s fold "
                 "of that filed gain, so a loss only the return has can be "
                 "carried back, and `tjs carryover` folds the closed year "
                 "on the gain its lock records as filed (not a damaged "
                 "lock or a partial-year snapshot), while `tjs estimate` "
                 "stays on the books and says what the lock holds. And the minimum tax carryover by "
                 "year of "
                 "origin — opening, expired, recovered, created, carried "
                 "out. With no supported [settings] province it uses a "
                 "federal-only estimate (no provincial tax, credit or "
                 "minimum-tax factor) and says so; the carry-forwards it "
                 "records are federal either way — never another "
                 "province's tables standing in."),
            Rule(R.CA_CARRY_02,
                 "The estimate's net capital losses are --other-losses, "
                 "else [estimate] other_losses, else the balance the "
                 "latest close-year lock before the project year carried "
                 "out (filed/<year>.json or prior_year_record); input you "
                 "give always wins.", cont=True,
                 keys=("prior_year_record",)),
            Rule(R.CA_CARRY_03,
                 "It prints where each carry-forward came from, and notes a lock older than last "
                 "year (that year's changes are missing). " + _OLDER_LOCK + "The unused losses it carries forward "
                 "leave out the part of the year's loss [carryover] claimed carries back (T1A), "
                 "as `tjs carryover` folds it; when the ledger can't be used, has no row for a "
                 "year with a loss to split, or can't tell (CA-CARRY-04), the carry-forward is "
                 "unknown, never the whole loss.",
                 cont=True),
            Rule(R.CA_CARRY_04,
                 "`tjs carryover` takes the balance a close-year lock recorded as carried out of its year as the running balance at that year end (the lock is "
                 "the record). Of the claims under earlier years, that year takes only the carry-back its lock recorded (none when it records none); the rest of "
                 "such a claim waits for a later year's loss. With no [carryover] claimed entry for that year, its APPLIED is the losses its lock applied, and "
                 "that much of its gain is used: none of it is offered again, to apply or as carry-back room. A year's own [carryover] claimed entry (the total "
                 "applied on its return) uses that much of its gain too: only the rest is offered to apply. On the row of the project year once closed, what its "
                 "return applied comes off the balance first, and claims under earlier years take what is left, as its lock's split does. In any locked year, "
                 "that year's own entry is met by what its lock applied: the rest takes nothing from a balance carried past that year, and only a later year's "
                 "loss can meet it. " + _BEFORE_BOOKS + "The ledger reads the record a lock's opening was taken from, and every record behind it in turn: a year closed in another "
                 "folder is its lock, not a rebuild (a record it can't read is left out). A year before the project year with no lock is rebuilt, and its row "
                 "meets a claim from its loss or the balance it took in; its return may have carried back nothing, or the same from a loss these books no longer "
                 "hold. A lock after it that took its opening from that year's record checks the row: opening no higher than the row left, the row stands; "
                 "higher, what the row carried back beyond that, past the cents of the loss rows behind the balance, is counted as waiting for a later year's "
                 "loss. A balance you typed ([estimate] other_losses, here or as the opening of the first lock after those years) settles none of it: set against "
                 "those years' nets it would say what they carried back (at least what the nets leave less the balance; after a lock, at most that too), but the nets "
                 "are the books' dispositions and the T5 box 18 gains named in [[capital_gains_dividends]], and a T3 box 21 gain, another box 18 gain or the FX gain "
                 "or loss on foreign cash on such a return is in none of them. The figure is shown beside the question as the nets' alone, never taken. An entry and "
                 "a typed balance the nets don't reconcile are both taken, and what must then be true is said: a loss from before the files, or a capital gain or "
                 "loss those returns held outside the nets. Where the two readings (those years carried back nothing, or what the books show) differ in the project "
                 "year's carry-back, with a loss left to split there (the estimate's own test: the balance carried in less the year's net, the RETURN row and the T5 "
                 "box 18 gains; a balance carried in can carry back in a gain year too), the ledger shows its working and says it can't tell: the estimate's "
                 "carry-forward, `tjs close-year` and `tjs handoff`'s comparison give no figure until [carryover] carried_back says what that year carried back (the "
                 "person's figure, shown as such, recorded in the lock and read there by later years; noted as not needed where a lock or the books give the same or "
                 "nothing rests on it, refused where it contradicts them, a recorded answer or the claims that year could meet) or that year's lock is read. An "
                 "opening whose record was closed again since checks nothing, and that lock is stale: the estimate's carry-forward is unknown and `tjs close-year` "
                 "stops until its year is closed again. A claim the lock took stays met however little the books rebuild. "
                 + _CARRY_BACK_YEARS,
                 cont=True),
            Rule(R.CA_CARRY_05,
                 "`tjs handoff` flags a next-year input that differs "
                 "from what the closed year carried out: [estimate] "
                 "other_losses, [carryover] claimed's entry for that year "
                 "(vs the loss applied, less the part this project's own "
                 "loss carries back to it, a T1A carry-back the record "
                 "predates), and [estimate] amt_carryover by year of "
                 "origin. "
                 + _HANDOFF_PROPOSED_YEARS,
                 cont=True),
            Rule(R.CA_RPT_11,
                 "`tjs instalments`: CRA instalments (ITA s.156) when "
                 f"net tax owing exceeds {_usd(_inst().THRESHOLD)} this "
                 "year and in one of the "
                 "two previous years — due March, June, September and "
                 "December 15 (the next business day on a weekend), on the "
                 "current-year, prior-year or CRA-reminder basis, with "
                 "s.161 interest at CRA's prescribed rate: on each due "
                 "date the least cumulative amount any supported method "
                 "requires by then (s.161(4.01)), interest charged on "
                 "each instalment from its due date less interest "
                 "credited on each payment from its date (CRA's A - B "
                 f"offset method, nothing charged at "
                 f"{_usd(_inst().INTEREST_MIN)} or less). A payment "
                 "made before January 1 counts only when its row says "
                 "`tax_year = YEAR`, and earns credit from January 1."),
            Rule(R.CA_INST_PRIOR,
                 "The prior-year test fails only when both earlier years' "
                 f"net tax is given and both are {_usd(_inst().THRESHOLD)} "
                 "or less; a year "
                 "not given is assumed to meet it, so instalments are "
                 "reported as required.", cont=True),
            Rule(R.CA_INST_INTEREST,
                 "Interest credited on early or extra payments only "
                 "offsets the charge: it is never refunded.",
                 cont=True),
            Rule(R.CA_INST_PENALTY,
                 f"The s.163.1 penalty is {_pct(_inst().PENALTY_SHARE)} of "
                 f"the net interest over the greater of "
                 f"{_usd(_inst().PENALTY_FLOOR)} and "
                 f"{_pct(_inst().PENALTY_ALT_FRACTION)} of the interest had "
                 "nothing been paid.", cont=True),
            *_ca_instalment_tables(),
            Rule(R.CA_SCAN_01,
                 "`tjs tips`: a US-domiciled dividend payer held in "
                 "a TFSA is flagged — the 15% US withholding is "
                 "unrecoverable there, while an RRSP is exempt under the "
                 "Canada-US treaty (not checked) and a taxable account "
                 "can claim the foreign tax credit. US withholding "
                 "follows the issuer's domicile, not its listing: the "
                 "domicile is a ticker.map `T1135 SYMBOL COUNTRY` line, "
                 "else the export's ISIN country, else the interlisted "
                 "master's (tobase.map); a US-listed payer domiciled "
                 "elsewhere is not flagged, and one whose domicile "
                 "nothing in the project records is flagged as a "
                 "condition (if the issuer is US-domiciled)."),
            Rule(R.CA_SCAN_02,
                 "A Canadian issuer held through its US listing in a "
                 "taxable account or TFSA while it pays dividends is "
                 "flagged: its Canadian line pays the eligible dividend "
                 "in CAD with no conversion. The Canadian line is the "
                 "ticker.map target, else a listing of the same root on "
                 "any Canadian venue (.TO, .V, .CN, .NE, .VN) seen in the "
                 "books — unless the exports show the two apart (the "
                 "Canadian line a depositary receipt, by a receipt word in "
                 "its name or a receipt venue the US line does not share; "
                 "or names of different "
                 "companies), and with a 'verify' unless their names are "
                 "equal. A DISTINCT pair is not one. An issuer the "
                 "project records as domiciled outside Canada (as "
                 "CA-SCAN-01 reads it) is no Canadian issuer, whatever "
                 "Canadian line it has: a Canadian listing does not make "
                 "a foreign corporation's dividends eligible ones, and "
                 "in a TFSA CA-SCAN-01 applies. Only a long holding "
                 "that received a dividend is one: a short position, and "
                 "a dividend in lieu paid (a short's charge), receive "
                 "none.", cont=True),
            Rule(R.CA_RPT_07,
                 "`tjs edge-cases`: every trade whose year or "
                 "superficial-loss verdict turns on a boundary — window "
                 "days counted on settlement dates as the engine counts "
                 "them, whatever tax_date says; income in the year its "
                 "dating rule gives it; crypto by its local and UTC "
                 "dates in local_timezone; written options against the "
                 "filed locks (prior_year_record included); the denied "
                 "losses carried into the next year from the pools at "
                 "the end of Dec 31 on the tax_date's own dates (on "
                 "trade dates a sale traded Dec 31 that settles in "
                 "January is this year's, its units gone)." + _YE_CROSSING),
            Rule(R.CA_RPT_08,
                 "`tjs close-year` records each closed year's sales, "
                 "year-end positions and cost (each superficial-loss "
                 "addition where the engine lands it, so a January "
                 "replacement's share is not in the Dec 31 cost; the "
                 "deferral it records in that cost is what the sales "
                 "before Dec 31 left of each addition, released in "
                 "their share as the engine's pools release it), and "
                 "trades settling in January; `tjs handoff` checks the next year starts "
                 "from exactly that, so no sale is reported twice or "
                 "never. It also flags a written option carried out of "
                 "the closed year that this project puts on another "
                 "premium timing than the record (taxed twice, or in no "
                 "return), and income or a sale the two projects date "
                 "on different sides of Dec 31 (a trust's record date, a "
                 "local_timezone re-dating), so it is reported once; "
                 "`option-boundary` and `handoff` read last year's record "
                 "through prior_year_record."),
            Rule(R.CA_RPT_09,
                 "The record states its country: `check-filed` and "
                 "`handoff` refuse one closed under US rules instead of "
                 "recomputing it under Canadian law, and the next year's "
                 "`carryover`, estimate and `amt` refuse it instead of "
                 "reading its carry-forwards (a US record carries no net "
                 "capital loss or minimum tax).", cont=True),
        ]),
        ("Planning tools (wash radar, sell-check, buy-check, rebuy, "
         "safe-to-sell, harvest, watch, div-estimate)", [
            Rule(R.CA_PLAN_01,
                 "They apply the superficial-loss rule above on settle "
                 "dates, each sale on its own (a replacement that backs "
                 "an earlier loss, even one whose window has closed, "
                 "backs a sale today too; quantities across a split are "
                 "compared in today's units): a loss whose replacement is still held "
                 "can be rescued by selling the replacement so that it is "
                 "no longer held when day 30 settles (VIOLATION prints the "
                 "last trade date that does it, on the listing's "
                 "calendar; once that date has passed it says the loss is "
                 "denied). Rows that settle the same day are replayed in "
                 "trade-date order, as the engine does, and a written "
                 "option's buy-back loss is exempt (CA-SL-11) outside the "
                 "gains files' year too. A loss sale today is dated on "
                 "its settlement as well (the first trading day from "
                 "today, settled the next trading day: a Friday sale "
                 "settles the Monday), and the date a held position "
                 "clears (LOCKED, EXITABLE, CAUTION) is the first "
                 "trading day whose sale settles after the buy's "
                 "settlement + 30, on the listing's calendar. Two "
                 "listings ticker.map or tobase.map books as one security "
                 "trade on their own calendars: a sell-by date is the "
                 "earlier of theirs and a clear date the later, so it "
                 "holds on either listing, and a full exit is every "
                 "taxable unit, on both listings and in every taxable "
                 "account. A buy denies, per unit bought back and held at "
                 "day 30, each in-window sale's loss per unit sold, "
                 "summed (one unit replaces a unit of each sale), up to "
                 "the smallest sale's units."),
            Rule(R.CA_PLAN_02,
                 "A long call on the shares bought in the window counts "
                 "as a replacement at its contract size (buy-check states "
                 "the denial per share and per standard contract); a "
                 "warrant, an "
                 "adjusted-series call or a futures option is a note to "
                 "check by hand, which sell-check and harvest repeat "
                 "whatever the row's verdict.", cont=True),
            Rule(R.CA_PLAN_04,
                 "Their verdicts cover the project's own accounts only and "
                 "say so: a purchase by your spouse or common-law partner, "
                 "or by a corporation you or they control (affiliated "
                 "persons, s.251.1), also makes a loss superficial, and "
                 "those accounts are not in the project."),
            Rule(R.CA_PLAN_05,
                 "`rebuy` lists every loss sale whose window is still "
                 "open with its re-entry date, the radar's own: the "
                 "first trading day, on the listing's calendar, whose "
                 "buy settles after the latest loss's window closes "
                 "(its settlement date + 30) — the window's last day "
                 "when a trade then settles the next day, the trading "
                 "day before a weekend it closes on — the same date "
                 "wash-radar and buy-check give (from that day the loss "
                 "no longer blocks a buy). A buy in any of your accounts counts, "
                 "an RRSP or TFSA included, where the denied loss is lost "
                 "for good; another listing of the same security "
                 "(ticker.map, tobase.map) counts too, so the date is the "
                 "later of the two listings' (a US buy settles on US "
                 "days), and an option series has its own date (only the "
                 "same series replaces it)."),
            Rule(R.CA_PLAN_06,
                 "`div-estimate` projects each held position's dividends "
                 "from its own history in the books (frequency, the "
                 "latest per-share amount on that schedule, shares held "
                 "now; a payment off the schedule, a special, is named and left out; a history too short to settle a schedule, one to three payments on a quarterly grid, is projected "
                 "quarterly, shown as assumed, until a quarterly date passes with the shares held and no payment) and dates each "
                 "projected payment by the income rule above (a Canadian "
                 "trust's distribution by its record date): planning "
                 "numbers, never a filed figure."),
            Rule(R.CA_PLAN_07,
                 "`option-yield` sums an underlying's option trades over "
                 "a window as money: premiums received and paid, the "
                 "profit or loss of the contracts closed in it (matched "
                 "per account and series, first in first out) and that "
                 "profit over the cost of the underlying's shares held "
                 "now in the options' currency (over the strike notional "
                 "open in the window where none are held; none where "
                 "their cost is in another currency, never converted), "
                 "annualized. Planning numbers, never a "
                 "filed figure: the s.49 timing of each premium is in the "
                 "gains."),
            Rule(R.CA_PLAN_08,
                 "`plot-tax` charts the tax the year's investment income "
                 "generated month by month: the estimator `estimate` "
                 "uses, run on the taxable accounts' gains and income "
                 "dated up to each month's end on the same inputs (other "
                 "income, carry-forwards, deductions, province), a "
                 "month's tax being that run less the month before's; "
                 "the running total through December is the year's "
                 "estimate. The foreign tax credit of a month's run is "
                 "the withholding the books record by its end (the "
                 f"{_pct(_te().CA_FOREIGN_WITHHOLDING)} assumption only "
                 "for an account that records none in the year), as "
                 "`estimate` credits the year's. Planning numbers, never "
                 "a filed figure."),
        ]),
        ("Project country", _ownership(c)),
    ]


def _usa(s: Dict[str, Any]) -> List[RuleSection]:
    c = _C.USA
    basis = _C.resolve_tax_date(c, s.tax_date)
    fut = _C.futures_settle_mode(s)
    xfer_acq = _transfers_as_acquisitions(s)
    return [
        ("Tax year and dates", [
            (Rule(R.US_DATE_01,
                  "A trade belongs to the year it is TRADED (tax_date = "
                  "\"trade\", IRS). A short sale closed at a loss is "
                  "realized when the shares are delivered to close it "
                  "(Reg. §1.1233-1(a)(1), Rev. Rul. 2002-44): a cover "
                  "traded in one year and settled in the next is a loss "
                  "of the next year, dated its settle date (one closed "
                  "at a gain keeps its trade date, §1259; a written "
                  "option delivers nothing, so its loss stays on the "
                  "closing trade, §1234(b)(1)). Recorded settlement stands "
                  "for cash-cover delivery; a direct share move uses its move "
                  "date. Different actual delivery requires manual reconciliation.",
                  keys=("tax_date",))
             if basis == "trade" else
             Rule(R.US_DATE_02,
                  "A trade belongs to the year it SETTLES (tax_date = "
                  "\"settle\"; the IRS uses the trade date).",
                  keys=("tax_date",))),
            Rule(R.US_DATE_04,
                 "Settle dates come from the broker when printed (one "
                 "earlier than the trade date is refused; one more than 7 "
                 "days after it is booked as printed and flagged). "
                 "Otherwise: T+1 (from 2024-05-28 in USD, 2024-05-27 in "
                 "CAD and MXN), T+2 from 2017-09-05, T+3 before (T+5 "
                 "before 1995-06-07 in USD and CAD); other "
                 "markets T+2 — from 2014-10-06 in the UK, the EU and "
                 "Switzerland (T+1 from 2027-10-11 in every EU currency, "
                 "sterling and the Swiss franc), 2016-03-07 in Australia "
                 "and New Zealand, 2018-12-10 in Singapore and 2019-07-16 "
                 "in Japan (T+3 before each), always in Hong Kong, and on "
                 "the North-American dates elsewhere; options T+1, but an "
                 "exercise or assignment takes its stock leg's date."),
            Rule(R.US_DATE_05,
                 "Days skip weekends and settlement holidays (US: NYSE and "
                 "Federal Reserve holidays; Canada: TSX holidays, "
                 "Remembrance Day, Truth and Reconciliation; elsewhere "
                 "weekends only). The cycle and calendar are the listing's "
                 "market, not the quote or settlement currency's, in every "
                 "parser (IB, Questrade, RBC and the generic importer, "
                 "one rule): a US-dollar unit listed on the TSX "
                 "(SAMPLF.U.TO) settles on the Canadian cycle and "
                 "calendar, a US stock settled in Canadian dollars on the "
                 "US one, and a US-dollar line listed on the LSE (.L) or "
                 "the ASX (.AX) on that market's cycle. A trade in US "
                 "dollars on a Canadian market also skips the US "
                 "settlement holidays (CDS settles US dollars only when "
                 "US clearing does: a TSX US-dollar unit bought the day "
                 "before Juneteenth settles the day after it); the trade "
                 "currency is the row's.", cont=True),
            Rule(R.US_DATE_06,
                 "The generic importer uses a mapped settle column (one "
                 "more than 31 days after the trade is refused, more than "
                 "7 is flagged), else this cycle (settle_on_trade_date = "
                 "true keeps the trade date); its futures and its $0 "
                 "option closes on the expiry day follow the two rules "
                 "below. An IB trade row's own settle date (a Flex "
                 "query's Settle Date Target) is its settle date (one "
                 "before the trade or more than 31 days after it is "
                 "refused); this cycle is the fallback when the "
                 "statement gives none, and IB futures and expiries "
                 "follow the rules below.", cont=True),
            Rule(R.US_DATE_07, "Crypto settles on the trade date;",
                 cont=True),
            Rule(R.US_DATE_08,
                 "an option expiry is dated its expiry day, and so is a "
                 "right or warrant expiry (the date in the row's "
                 "description, \"AS OF\" or \"EXP\", when it is at most "
                 "7 days before the posting date; else the posting "
                 "date), settled the same day.", cont=True),
            Rule(R.US_DATE_14,
                 "An expiry the broker posts later (Questrade and RBC post "
                 "it the next business day) is moved back to the "
                 "contract's expiry date when posted at most 7 days after "
                 "it; one posted later keeps its posting date.",
                 cont=True),
            Rule(R.US_DATE_15,
                 "A trade in the same contract on its expiry day settles "
                 "no later than the expiry, even when the broker prints a "
                 "later settle date.", cont=True),
            Rule(R.US_DATE_16,
                 "Webull prints the SETTLE date: it is the row's settle "
                 "date and the trade date is walked back one settlement "
                 "cycle over business days (a sale printed Jan 2 traded "
                 "Dec 31, so under trade dates it is the earlier year's); "
                 "an option expiry row's date is the expiry itself.",
                 cont=True),
            (Rule(R.US_DATE_09,
                  "Futures and futures options settle on the TRADE date "
                  "(futures_settle = \"trade\": variation margin settles "
                  "the P/L daily).", keys=("futures_settle",))
             if fut == "trade" else
             Rule(R.US_DATE_12,
                  "Futures and futures options settle on the next "
                  "settlement day (futures_settle = \"next_day\").",
                  keys=("futures_settle",))),
            Rule(R.US_DATE_SESSION,
                 "A trade is dated by its exchange's trade date, not the "
                 "broker's clock: IB stamps US Eastern time, so a US stock "
                 "or ETF filled in the overnight session (20:00 ET or "
                 "later, Sunday to Thursday nights, and its after-midnight "
                 "part on a day the NYSE is closed) trades on the NEXT "
                 "trading day and settles from it (a Dec 30 20:30 fill "
                 "trades Dec 31 and settles in January). So does a "
                 "futures or futures-option fill in its venue's evening "
                 "session or on a weekday the exchange is closed: a "
                 "CME contract in any currency, or a US-dollar contract "
                 "on a venue with no session data, in the CME evening "
                 "session (18:00 ET "
                 "or later, Sunday to Thursday), a Montreal Exchange one "
                 "from 20:00 ET (any evening, Canadian trading days), and "
                 "from May 29, 2026 (17:00 ET) a CME fill after the 17:00 "
                 "ET close, on a Saturday or on a Sunday (the 24/7 crypto "
                 "contracts' weekend session); and a US-dollar "
                 "option filled in Cboe Global Trading Hours (20:15 ET or "
                 "later, Sunday to Thursday, or on a weekday the exchange "
                 "is closed: the holiday session) on a root with that "
                 "session: "
                 + ", ".join(sorted(_evening_roots())) + " (market data "
                 "shipped in taxjson/data/markets.toml, extended or "
                 "overridden by ticker.map `EVENING ROOT [NO]` lines; the "
                 "run notes once per root when the built-in list moved a "
                 "fill). A fill on the ASX, HKEX, "
                 "Tokyo, Singapore or NZX exchanges (an AUD, HKD, JPY, SGD "
                 "or NZD row, any asset class, but for a future on a venue "
                 "named above) is dated and timed in the "
                 "exchange's local time. Every other fill keeps the clock "
                 "date. A "
                 "moved fill sorts before that day's other trades; the "
                 "broker's stamp is kept (broker_time)."),
            Rule(R.US_DATE_13,
                 "Rows at the same date and time keep the export's row order (Webull "
                 "prints no clock time, nor does the generic importer unless its "
                 "date format has one; Questrade stamps midnight): a write listed "
                 "before its same-day buy-back is a short sale closed by the "
                 "buy-back, and FIFO takes same-moment lots in that order. A "
                 "Questrade file written by `tjs fetch` (the taxjson-fetch plugin) "
                 "keeps the API's row order within a day, and a re-fetch merge keeps "
                 "it too. A newest-first export is read bottom-up (each of one "
                 "account's downloads pasted into one file in its own direction); "
                 "rows of different accounts at one moment follow the accounts' "
                 "names in alphabetical order (not their order in taxjson.toml), in "
                 "the run and in every recompute of the blended book (check-filed, "
                 "audit, wash-sales --explain). Fixed places at one moment: an "
                 "opening balance first, an assignment's option leg before its stock "
                 "leg, a split before the trades; basis adjustments last. A split "
                 "takes effect at its clock stamp; a rename (a split to a new "
                 "ticker) that its new ticker trades ahead of takes effect at the "
                 "day's open, because the new ticker cannot trade before it, unless "
                 "the old ticker also traded earlier that day: then the stamp stands "
                 "and a warning says so. A basis adjustment read from an export (a "
                 "return of capital, the generic importer's adjust row) is stamped "
                 "09:30:00 by every importer, whatever clock its row carries (the "
                 "broker's posting): on its day it follows the rows stamped 09:30:00 "
                 "or earlier (every trade of an export with no clock) and precedes "
                 "those clocked later. The generic importer's other rows keep its "
                 "date format's time (an opening row: 00:00:00); a .tt ADJUST line "
                 "the time written on it." + _UNTIMED_ORDER),
            Rule(R.US_DATE_17,
                 _DOWNLOADS_ORDER + ", which decides which lot FIFO takes; "
                 "give such rows distinct times or put them in one file.",
                 cont=True),
            Rule(R.US_DATE_03,
                 "Interest and other income belong to the year they are "
                 "paid."),
            Rule(R.US_INC_DATE_DIV,
                 "Dividends and payments in lieu belong to the year they "
                 "are paid, not the record or ex-dividend date (the "
                 "January fund and REIT dividends below aside)."),
            Rule(R.US_INC_DATE_ROC,
                 "A return of capital (nondividend distribution) lowers "
                 "basis on the date it is paid."),
            Rule(R.US_DATE_10, _TT_DATES),
            Rule(R.US_DATE_11, _tz_rule_text(s),
                 keys=("local_timezone",)),
            Rule(R.US_INC_DATE_RIC,
                 "A fund (RIC) or REIT dividend declared in October-"
                 "December, payable to holders of record then, and paid in "
                 "January is received on Dec 31 (§852(b)(7), §857(b)(9)). "
                 "The exports do not say which payer is a fund: taxjson "
                 "keeps the pay date, WARNS about a January dividend whose "
                 "ex or record date is in October-December, and dates the "
                 "payments listed in ric_january_dividends (\"SYMBOL\" or "
                 "\"SYMBOL YYYY-01-DD\"; a bare root is that fund's US "
                 "listing only, never another class or a .TO listing"
                 + (f"; now: {', '.join(_ric_list(s))}" if _ric_list(s)
                    else "") + ") on Dec 31 of the prior year; a moved "
                 "payment is listed on the console (ATTENTION) in both "
                 "project years, since one of them leaves it out, and the "
                 "tax withheld on it moves with it. Form "
                 "1099-DIV is authoritative.",
                 keys=("ric_january_dividends",)),
        ]),
        ("Currency", [
            Rule(R.US_FX_01, "Amounts are in USD.",
                 keys=("base_currency",)),
            Rule(R.US_FX_02,
                 "Other currencies are converted at the Yahoo Finance daily rate for its date "
                 "(the settle date for trades; income, withholding and fees the day they are "
                 "paid). The rates file carries each rate over weekends and holidays for up to 7 "
                 "days, and a day with no row there uses the latest row of the 5 days before, so "
                 "a rate up to 12 days old is used. A row dated after Yahoo Finance's last closed "
                 "day (today, a trade settling after today) takes its rate, the books not clean "
                 "until a run's rates hold its day's (`tjs run`, `tjs sum` and `tjs checklist` "
                 "say it): of the filed year or an earlier one, the filing commands refuse it, "
                 "and `tjs sum` and `tjs estimate` answer it with a warning while the year runs "
                 "and refuse it once the year has ended; a later year's row is only said, and a "
                 "sheltered account's is said aside. `tjs run` asks at most once an hour while "
                 "the file lacks the rate of the last day the books need (the year's last day, or "
                 "today while the year runs). A row with no rate after that, or a currency with "
                 "no rates at all, stops the run naming the row's date and currency pair — "
                 "taxjson carries no built-in rate (the stand-alone converters accept your own "
                 "rate with --default-rate). `tjs fx-cash` counts a cash event with no rate row "
                 "in those 5 days as unrated (named in its report), `tjs crypto-sends` leaves a "
                 "send (and a stablecoin pool row) with none unpriced; `tjs div-estimate`, `tjs "
                 "stress` and `tjs harvest` estimate at the newest rate.", cont=True),
            Rule(R.US_FX_03,
                 "Gains on holding foreign cash (§988) are ordinary income, "
                 "not capital gains, and are NOT in the Form 8949 totals; "
                 "`tjs fx-cash` applies one method: every spend of a foreign "
                 "currency is a disposition, with one pooled average basis "
                 "per currency across the taxable accounts; a conversion is "
                 "at the US-dollar amount actually paid or received, its "
                 "commission included; a move between two of your own "
                 "accounts in the books is not a disposition (the units and "
                 "their basis stay in the one pool while in transit); money "
                 "from outside the books has the basis you declare (the "
                 "day's rate only when you opt in with `spot`), and money "
                 "leaving them is declared too; a negative balance in a "
                 "broker account is a debt in that currency, realised when "
                 "repaid. The whole net counts: there is no $200 annual "
                 "exemption, and the §988(e) exclusion for personal "
                 "transactions is not modelled. The cash a corporate action "
                 "pays (cash in lieu of a fraction, §356 boot) is currency "
                 "received; a share-for-share exchange and securities moved "
                 "in kind (into or out of a retirement plan, or arriving at "
                 "the broker's book value) move none; a stablecoin is "
                 "property (US-CRYPTO-02), never cash. The default ledger "
                 "reads only the trades and income, so its figure is NOT "
                 "RELIABLE and is never shown as reportable; the opt-in "
                 "ledger v2 (fx_cash_ledger = \"v2\", under audit) reads "
                 "conversions, deposits, withdrawals and statement balances "
                 "and computes nothing — listing why — instead of guessing; "
                 "an account of a broker whose export it does not read "
                 "(Webull, the generic importer) that moves foreign cash is "
                 "refused until its .tt cash lines are declared complete "
                 "(`CASHBOOK <book> complete`).",
                 keys=("fx_cash_gains", "fx_cash_ledger",
                       "fx_cash_inflow_cost")),
        ]),
        ("Basis and holding period", [
            Rule(R.US_BASIS_01, "First in, first out per account"),
            Rule(R.US_BASIS_02,
                 "(specific-lot identification is not supported).",
                 cont=True),
            Rule(R.US_BASIS_03,
                 "Purchase commissions add to basis; sale commissions "
                 "reduce proceeds.", cont=True),
            Rule(R.US_BASIS_COMMREFUND,
                 "A commission refunded later ("
                 + _COMMREFUND_ROWS + ") is netted against that "
                 "trade's commission: a lower basis for a purchase, higher "
                 "proceeds for a sale. The trade may be in another "
                 "statement of the account (a December trade refunded in "
                 "January); a refund naming one execution of an order "
                 "nets against that order."
                 + _COMMREFUND_NO_TRADE, cont=True),
            Rule(R.US_HOLD_01,
                 "Long-term when held more than one year, otherwise "
                 "short-term." + _US_SHORT_HOLDING),
            Rule(R.US_HOLD_02, "(Rev. Rul. 66-7 for month-end purchases).",
                 cont=True),
            Rule(R.US_HOLD_03, "A stand-alone short sale is short-term.",
                 cont=True),
            Rule(R.US_BASIS_06,
                 "Identical property is the same symbol with its listing "
                 "suffix (.US, .TO). A Canadian listing is ROOT.TO "
                 "whatever venue the input names (.V on a CAD row, .VN, "
                 ".CN, .NE; a dotted preferred series), for broker "
                 "exports and .tt lines alike; two other listings are one "
                 "security only when ticker.map joins them; renames are "
                 "dated events (US-BASIS-RENAME)."),
            Rule(R.US_BASIS_CODES,
                 "A broker's internal security code (Questrade writes "
                 "one letter + digits, e.g. X000123, on rows of shares "
                 "transferred in) is the line a currency-journal leg "
                 "of the same description in the same account and "
                 "currency names (Questrade's BRW \"... JOURNAL "
                 "POSITION FROM CAD\": the security's US-dollar line); "
                 "else the security the account's own "
                 "trades of the same description name (a spinoff or "
                 "rights leg read by its own name, never its parent's; "
                 "one listing only); else the security "
                 "of the transfer it arrived by (an outgoing transfer of "
                 "the same quantity in another export of the project, up "
                 "to 10 days before the arrival and 3 after, whose "
                 "security name agrees — one candidate only, and none "
                 "naming another share of the company); else, for a "
                 "code with no transfer-in, the one listing in the "
                 "project's books whose name is EQUAL to it, or the one "
                 "listing of the same broker's descriptions of which its "
                 "description is a cut-off prefix (the description is "
                 "exactly the export's width, three strong words "
                 "before the cut, no designator cut off). Names are "
                 "compared once case, punctuation, generic share words, "
                 "corporate-form words (INC, CORP, LTD), common "
                 "abbreviations (RES = RESOURCES, MFG, HLDGS, N V = NV, "
                 "& = AND) and broker boilerplate (REPSTG ..., TRANSFER "
                 "IN ..., a broker's name, IB's /domicile) are set aside. "
                 "The share designators always count: the class letter, "
                 "voting / subordinate / multiple voting, ADR vs "
                 "ordinary, preferred, units, warrants, rights, NEW — "
                 "class A is never booked as class C; only a transfer "
                 "that pairs by quantity and date with no other leg in "
                 "the window tolerates a class letter or ORDINARY / ADR "
                 "stated by ONE broker only, and not when a designator "
                 "was cut off with the boilerplate. A code's "
                 "kind and class are read over ALL of its descriptions "
                 "(a spinoff or rights leg by its own name only, never "
                 "its parent's class letter) and a listing's over all "
                 "its names: a code any row of which states a warrant, "
                 "right, preferred share or class letter is never booked "
                 "as a listing whose name states none or another, and a "
                 "code that states none never as a listing that does "
                 "(one plain-worded row of a warrant code does not make "
                 "it the common). UNITS is no kind of security in that "
                 "reading over all descriptions: a trust, REIT, fund, "
                 "ETF or LP is worded \"TRUST UNITS\" / \"UNITS DIST ON "
                 "...\" on some rows only; a SPAC unit is told apart by "
                 "its bundle wording (its warrant word, its class "
                 "letter), never by the word UNIT. Every row of a "
                 "code, and the spinoff / rights chain Questrade books "
                 "under it, is booked under the one listing it resolves "
                 "to. Questrade's event "
                 "wording (CASH DIV ON ..., COMMON STOCK ...) is cut "
                 "from its own descriptions only, a designator after "
                 "COMMON STOCK kept. "
                 "Inferred codes are listed in "
                 "one note per account and by `tjs transfers`; any "
                 "ticker.map rule naming the code (a rename, DELETE, "
                 "DISTINCT, a dated RENAME) wins and is recorded as such; "
                 "a code nothing identifies stays a security of its own "
                 "(ATTENTION, once per code, naming a near match and the "
                 "GLOBAL line to add if it is right). Identification "
                 "only: no tax rule changes.", cont=True),
            Rule(R.US_BASIS_RENAME,
                 "A ticker change is a dated event in the books (a broker "
                 "corporate-action row; a .tt line `RENAME YYYY-MM-DD OLD "
                 "NEW` in any account's .tt file, which applies to every "
                 "account of the same kind (securities or crypto, "
                 "US-CRYPTO-RENAME) whose books hold OLD before the date (units a `.tt` `OPENING "
                 "... cost=unknown` line opens on or before the date are held: they carry to NEW at "
                 "their unknown basis) and is recorded once; a "
                 ".tt SPLIT line; or, legacy, a ticker.map line `RENAME "
                 "OLD NEW YYYY-MM-DD`, still read): on that date the basis "
                 "lots and their holding periods carry from OLD to NEW, "
                 "and the wash-sale rule treats OLD before the date and "
                 "NEW after it as one security. A trade in OLD after "
                 "the date is a different security unless the declaration "
                 "says it is the renamed shares (`late=fold`, booked as "
                 "NEW); `late=separate` records another company reusing "
                 "the ticker. Such trades are listed by `tjs renames` "
                 "and stop `run --strict` until declared (a short one "
                 "makes is no purchase missing from the files: "
                 "`find-missing-history` names the declaration as its "
                 "fix, and `--write-missing-history` writes no opening "
                 "for it); a line's "
                 "late= applies to its own account's late rows and to "
                 "every account without a line of its own that held OLD "
                 "before the date (another account's line may choose "
                 "otherwise for its rows); an account that did not hold "
                 "OLD keeps its OLD rows as OLD, listed as undeclared, "
                 "unless its own line says late=fold. An account's late "
                 "rows are the ones the engine takes after its own "
                 "rename row: the engine orders by trade date and clock "
                 "time, so an OLD row booked before its broker's rename "
                 "row (an earlier date, or earlier that day than an "
                 "evening corporate-action row) is still OLD. "
                 "Every declaration of one change is one event, dated "
                 "the earliest declared; the changes apply in date "
                 "order, so a ticker changed twice (A to B, then B to "
                 "C) carries the position both times, on one date too "
                 "(any rename row into B on the date, the broker's "
                 "included, counts as holding B). A declaration naming "
                 "the symbol ticker.map gives OLD (GLOBAL RAW OLD) books "
                 "on the RAW rows too. "
                 "A declaration no account's books carry (no account of "
                 "its kind holds OLD before the date: a typo of the "
                 "symbol, a late date) books nothing: a Warning names "
                 "the line, `tjs renames` lists it and `run "
                 "--strict` stops. "
                 "Declarations that cannot all be true stop the "
                 "run naming the lines: OLD renamed to two symbols, one "
                 "change on two dates more than a week apart, a cycle "
                 "(A to B and B to A), one account choosing both "
                 "late=fold and late=separate." + _RENAME_ROWS + " An undated "
                 "rename (GLOBAL, or RENAME without a date) applies to "
                 "every row of OLD. "
                 "IB's temporary symbol (a time stamp YYYYMMDDHHMMSS before "
                 "the ticker, given around a corporate action) listed "
                 "under the ticker's own contract id is that ticker: "
                 "its rows are booked as the ticker, no ticker.map line "
                 "needed (a ticker.map line naming the stamped symbol, in "
                 "any keyword, wins: it keeps its rows); a ticker change "
                 "IB shows only as one contract id under two symbols is "
                 "booked as this dated event (OLD the symbol whose trades "
                 "end first, the date 00:00 on NEW's earliest row of any "
                 "section — a trade, a transfer, a corporate action, a "
                 "dividend, a return of capital; the dates "
                 "are that contract id's own, read from every IB account "
                 "of the project: one decision and one date in every "
                 "account — a ticker another company "
                 "used has its own id), never toward a "
                 "temporary symbol or IB's `.OLD` placeholder, with a "
                 "Warning naming the way out "
                 "(ticker.map `DISTINCT OLD NEW`: two securities; a .tt "
                 "`RENAME ... late=separate`), only when the rows date it: "
                 "OLD's last row that moves a position or its cost (a "
                 "trade, a transfer, a corporate action, a return of "
                 "capital — not a dividend, withholding or payment in "
                 "lieu, which stay OLD's income) on an earlier day than "
                 "NEW's earliest row. Otherwise — NEW's rows begin on or "
                 "before that row, a symbol is listed under several "
                 "contract ids in one statement — nothing is booked and "
                 "an ATTENTION line gives the .tt line `RENAME <date> OLD "
                 "NEW` (NEW's earliest row in any account) and why. "
                 "Nothing is booked from the contract id when the "
                 "account's rows book the change (a split that changes "
                 "the symbol, a merger the corporate-action stage books, "
                 "a .tt SPLIT row moving OLD to NEW); a corporate action "
                 "that names both but books nothing (a CUSIP/ISIN change "
                 "row) leaves the contract id's verdict in force. Nor "
                 "when a declaration renames OLD to another symbol (it "
                 "decides; ATTENTION); a .tt RENAME line or a ticker.map "
                 "rule joining the two in the rows' direction books it "
                 "instead — one dated after an IB account's first NEW "
                 "trade or transfer stops the run naming that account "
                 "and day, and one declaring NEW to OLD while the rows "
                 "date OLD to NEW is an ATTENTION line. A "
                 "weaker look-alike (Questrade, RBC, Webull: two symbols "
                 "sharing a description, the new one going short) is only "
                 "suggested, as the .tt line. A RENAME naming an option "
                 "contract or a future is refused: a contract never "
                 "becomes shares (or shares a contract) by a ticker "
                 "change, an option follows its underlying's change (the "
                 "stock's line is the one to write), and another expiry, "
                 "strike or right is another contract. A RENAME between "
                 "two spellings of one listing in the books (a Canadian "
                 "venue folds into .TO: A.TO and A.CN) books nothing, "
                 "said as an Info line. A legacy ticker.map dated RENAME "
                 "naming an option or a future is refused the same "
                 "way, and so is an undated ticker.map line (GLOBAL, "
                 "TOBASE, JOURNAL, RENAME without a date) joining an "
                 "option or a future with shares, an option with a "
                 "future, or two option contracts of another expiry, "
                 "right, strike or market; a respelling of one contract "
                 "(the same expiry, right, strike and market) may be "
                 "joined." + _RENAME_OPTIONS, cont=True),
            Rule(R.US_XLIST_01,
                 "Two listings of one company's same class of shares (a "
                 "US line and its Canadian line, two currency lines of "
                 "one share) are one security: one set of lots, "
                 "identical for the wash-sale rule. An ADR and the "
                 "ordinary shares it represents are never joined "
                 "automatically. `tjs run` joins two listings itself, "
                 "as a ticker.map TOBASE line would, when a transfer "
                 "journal pairs them uniquely (an out-leg of one and an "
                 "in-leg of the other in your accounts, the same "
                 "quantity, within 5 business days, weekends not "
                 "counted) and the exports' security "
                 "names are EQUAL word for word once normalised (case, "
                 "punctuation, abbreviations, broker wording — a "
                 "dealer's event and trade-confirmation wording such as "
                 "CASH DIV ON, UNSOLICITED, WE ACTED AS PRINCIPAL, AVG "
                 "PRICE, its desk codes (a share designator in it "
                 "kept) — and the "
                 "generic words COMMON / SHARES set aside) — the "
                 "corporate form (LP, CORP, TRUST, FUND differ) and every "
                 "share designator (class, voting, ADR, preferred, unit, "
                 "HEDGED ...) included; a name that is a subset of the "
                 "other, or states a designator the other leaves out, is "
                 "not joined. "
                 "A broker's explicit journal between the two listings — one "
                 "account, one day, the same quantity, both legs in the "
                 "broker's journal wording (RBC's TFR \"TRANSFER TO C$\" / "
                 "\"FROM U$\" with its J reference, IB's InterDepot, "
                 "Questrade's BRW JOURNAL POSITION) — compares the two "
                 "legs' OWN names on that day instead of every name "
                 "either listing ever had (a fund renamed later, a "
                 "listing another broker names with other designators), "
                 "and a corporate-form word (LTD, CORP, INC ...) that ENDS "
                 "one leg's name while the other ends with none (never a "
                 "form word inside a name, never LP: a partnership is "
                 "not the company), or a leading THE, or a "
                 "NEW after a generic share word (\"COM NEW\"), does not "
                 "block it; corporate forms both names state must agree, "
                 "every share designator counts, and a name of either "
                 "listing that names another company refuses. Legs that "
                 "pair on their day pair before legs days apart, and a "
                 "reference the broker writes on both legs of one "
                 "journal (RBC's J~ reference, Questrade's journal pair) "
                 "pairs those two and no others, inside their account, "
                 "before any other leg is looked at: another account's "
                 "transfer of the same listing on that day never "
                 "cancels one of them, and a leg left over from such a "
                 "pair pairs with legs of its own account only. A "
                 "listing that several "
                 "such journals map onto (the base-currency line, its "
                 "other-currency line under two symbols over the years) "
                 "is no ambiguity when the listings mapped onto it are "
                 "one security with each other too — each one's own "
                 "name equal to the shared listing's name of its day "
                 "word for word, or their own names agreeing as a "
                 "journal's legs' must (a PLC and a CORP that each match "
                 "a name stating no form are two listings, suggested), "
                 "and never when the names of the two listings state "
                 "different corporate forms (an LP and a CORP, or an LP "
                 "and a name with no form) even if each journal's legs "
                 "name the shared listing word for word; "
                 "and a transfer between two listings "
                 "such a journal joined is part of that join when its "
                 "legs' names agree as a journal's must. "
                 "Each join is a Warning naming the pair and "
                 "the `DISTINCT X Y` ticker.map line that undoes it. A "
                 "ticker.map rule renaming either listing, or a DISTINCT "
                 "line for the pair, always wins, read through the map's "
                 "rename lines (GLOBAL / TOBASE / JOURNAL): when they book "
                 "the out-leg as the in-leg's other listing (`TOBASE "
                 "QZB.US QZA.TO`, QZA.US in), or as the symbol they book "
                 "that other listing as, the in-leg is that listing too "
                 "and is joined to it in the base-currency books (the "
                 "base currency's listing kept: `TOBASE QZA.TO QZA.US`, "
                 "the map's own line chained on, unless the map already "
                 "renames QZA.TO; a Warning like any join); a pair the "
                 "map refuses whose legs' names agree and which it books "
                 "as two different symbols (no DISTINCT line keeping them "
                 "apart) leaves both legs unpaired (units leaving one "
                 "security, arriving in another): a Warning naming both "
                 "legs and the line that books them as one, and `run "
                 "--strict` stops; anything less certain "
                 "stays a suggestion (`tjs ticker-map --suggest`) — "
                 "but two listings whose names name different companies "
                 "(no leading company word in common, nor the same "
                 "leading words once spaces and hyphens are set aside: "
                 "OPEN QZX and OPENQZX are one company, its names "
                 "compared word for word) are never joined "
                 "nor suggested, and a .US symbol whose rows name two "
                 "different companies, one of them a Canadian-listed "
                 "fund's US-dollar units, is a symbol collision: a "
                 "Warning and the EXTRACT line that gives the fund's "
                 "rows their own symbol (ROOT.U.TO), never a join "
                 "through it. A "
                 "Canadian broker's currency journal (Questrade BRW: a "
                 "security's CAD and US-dollar lines) is not expected "
                 "in a US project: its legs are read as such a transfer "
                 "journal, never joined on the broker's pairing alone."),
            Rule(R.US_XLIST_02,
                 "Each listing's symbol is read from the evidence, not "
                 "the row currency alone: Questrade and RBC write a bare "
                 "ticker and a currency, and a broker may file one "
                 "listing on the other currency's row (Questrade files "
                 "interlisted shares that arrived from another broker "
                 "under the TSX ticker on a USD row). Such a symbol is "
                 "the other listing (ROOT.US read as ROOT.TO) when its "
                 "transfer-in is the unique arrival of a transfer out of "
                 "the same quantity within 5 business days, under an EQUAL name, "
                 "of the same ticker's other listing or of ANOTHER ticker "
                 "on the same currency's listing (two US tickers never "
                 "name one company's identical shares); or, for shares "
                 "that arrived on a USD row by a transfer the books do "
                 "not pair, when ROOT.TO is in the project's books under "
                 "an equal name (shares bought at the broker keep the "
                 "listing its USD trade rows name); or when the same "
                 "broker's ROOT.US was read as ROOT.TO in another of "
                 "your accounts on that account's own evidence, under an "
                 "equal name (the broker files that security's TSX "
                 "listing on USD rows): units that came in by a transfer "
                 "or a dividend reinvestment, and their sales — never "
                 "an account's purchase on a USD trade row, which keeps "
                 "the US listing. A dividend reinvestment (Questrade REI) of a bare "
                 "ticker on the other currency's row buys the listing "
                 "the account trades under the same name and root, as "
                 "the dividend it reinvests does. Never when a ticker.map line names the "
                 "symbol in any keyword (a rename, DELETE, DISTINCT, or a "
                 "lookup line: QUOTE, T1135, CRYPTO, STABLE, MULT, an "
                 "EXTRACT target; `DISTINCT ROOT.US ROOT.TO` keeps the row "
                 "currency's listing), when another broker that names "
                 "its listings trades ROOT.US, when a rename row joins "
                 "the two tickers, or when the account also holds the "
                 "other listing in another currency (then a TOBASE line "
                 "is suggested; when the map books the transfer's "
                 "out-leg as that other listing, the transfer journal "
                 "joins the two in the base-currency books instead, "
                 "US-XLIST-01). The out-leg is read through the map's "
                 "rename lines (GLOBAL / TOBASE / JOURNAL): it is the "
                 "listing the books hold it as. Every row of the symbol in that "
                 "broker's exports of the account takes the listing; "
                 "each correction is a Warning, and `tjs ticker-map "
                 "--suggest` shows the equivalent explicit lines. A Questrade "
                 "split row is booked as before; where the "
                 "account's rows fit another reading of the lines it splits (the "
                 "names the exports use for each line and the shares each holds), "
                 "the run says both readings, the rows and the reason, no line "
                 "offered: a Warning to check, nothing refused."),
            Rule(R.US_XLIST_03,
                 "A journal you declare in an account's .tt file, `JOURNAL "
                 "YYYY-MM-DD FROM TO QTY` (QTY units moved from listing "
                 "FROM to listing TO of one security inside that account), "
                 "is not a sale: the two listings are one security (one "
                 "set of lots, identical for the wash-sale rule, the lots "
                 "keeping their basis and holding periods), joined as a "
                 "TOBASE line would, when something shows they are "
                 "listings of one security — one root (QZG.US, QZG.TO and "
                 "QZG.U.TO; only a markets.toml venue suffix is set "
                 "aside: QZG.A and QZG.B, QZG.WS and QZG.L are two "
                 "roots; a depositary receipt — written on a venue "
                 "markets.toml marks as listing receipts (a CDR, "
                 "QZG.NE) when the other is written on another venue "
                 "that lists none, or named as one in the exports (CDR, "
                 "ADR after the name; a receipt word inside the "
                 "company's name only when no name of the other has "
                 "one) — is its own "
                 "security, never one root with the share), or names "
                 "that agree as a broker journal's "
                 "two legs' must, and no names of two different "
                 "companies; otherwise the line stops the run and a "
                 "ticker.map `TOBASE FROM TO` line is the deliberate "
                 "join — the same in a "
                 "Canadian project (CA-XLIST-04); a broker's currency "
                 "journal is not joined on its pairing alone here "
                 "(US-XLIST-01). In the native-currency books, which "
                 "keep the two listings apart (holdings, `tjs sanity`, "
                 "the native view; the tax books join them, so Form "
                 "8949 has no such row), units journaled into a listing "
                 "that holds a short cover that short first, as a "
                 "purchase there would (a broker's statement shows the "
                 "net): the cover's cost is the delivered lots' own "
                 "basis and only the rest move as lots. The native view "
                 "dates that gain or loss on the journal's date, "
                 "short-term; the tax books date it on the sale. Its two transfer legs are booked with the "
                 "account's transfer evidence, never as a purchase or a "
                 "sale, and move units inside that account only: they "
                 "never pair with another account's transfer (a move of "
                 "your own, the end of a transfer-in from outside the "
                 "books, an in-kind move), and neither does a broker's "
                 "journal pair (a reference several legs share: one "
                 "journal when its out-legs name one listing and its "
                 "in-legs one, the same units within 5 business days; "
                 "its legs pair inside their account "
                 "first). The missing-history checks read only the "
                 "journal's days as a journal's (buys before sales): "
                 "the legs' own days and, within 5 business days of "
                 "them in that account, the one nearest day whose trades "
                 "are the journal's own (its units of the FROM listing "
                 "bought and of the TO listing sold; another quantity or "
                 "direction is not its own); a "
                 "TOBASE line names no journal day and a sale and rebuy "
                 "of one listing is never one (missing history, with "
                 "the .tt JOURNAL line to add named). A journal whose two legs the broker's rows already "
                 "hold (the same account, symbols and quantity, within 5 "
                 "business days) is booked from them, not twice (an Info "
                 "line); with one leg there, only the other is booked. A "
                 "ticker.map rule naming either listing wins; a DISTINCT "
                 "line keeps them two securities (a Warning). An option "
                 "contract or a future is never journaled: such a line is "
                 "refused, as is one dated in the future or moving an "
                 "implausible quantity; two identical lines are one "
                 "journal (a Warning); a line moving more units than the "
                 "broker's own journal between the same listings on its "
                 "date stops the run, and one dated a business day from "
                 "it (or on its trades' day) is booked and said as a "
                 "Warning; a line ending `separate` is a journal of its "
                 "own, booked in full (never settled against the "
                 "broker's legs, never said as a restatement). The legacy "
                 "ticker.map `JOURNAL FROM TO` line is read as `TOBASE "
                 "FROM TO`, said once per run; `tjs format-map "
                 "--write` rewrites it."),
            Rule(R.US_XLIST_04,
                 "Two listings are never joined on their names alone, but "
                 "a loss on one listing in a taxable account, in the tax "
                 "year, with another listing of the same root (QZG.US, "
                 "QZG.TO, QZG.U.TO; a class share's root also without "
                 "its class letter: QZG.B.TO and QZG.US) bought within 30 "
                 "days before or after it (trade dates; no still-held "
                 "test) in any of your "
                 "accounts, IRAs included, is a possible wash sale "
                 "(substantially identical securities, §1091) when the "
                 "exports name the two listings EQUALLY word for word "
                 "once normalised (US-XLIST-01) — the names of the loss's "
                 "own rows and the purchase's own rows (their account and "
                 "broker) — or name one company with names that differ "
                 "ONLY in the voting-share phrase one of them ends "
                 "with (the same words inside a company's name are its "
                 "name), when "
                 "no name of either listing states a class letter or a "
                 "second voting class (never for a depositary receipt or "
                 "two companies): a Warning naming the "
                 "ticker.map line that makes them one security (`TOBASE "
                 "FROM TO`, the loss then disallowed) and the one that "
                 "keeps them two (`DISTINCT A B`); `tjs ticker-map "
                 "--suggest` offers the TOBASE line "
                 "and `run --strict` stops until the map "
                 "has one of the two. Nothing is disallowed until then; "
                 "a listing with no name in the exports is not flagged. A "
                 "DISTINCT line naming the US listing bare (`DISTINCT "
                 "QZG QZG.TO`) answers it: beside a share listing a bare "
                 "ticker also names the US listing, QZG.US, as every "
                 "parser spells a broker's bare US ticker (an Info "
                 "line says so); a GLOBAL or TOBASE line so written is "
                 "not re-read (it would join pools): a Warning names "
                 "the line to write."),
            Rule(R.US_XLIST_05,
                 "A US project does not read tobase.map, the interlisted "
                 "master's pairs (Canada only for now: CA-XLIST-06; "
                 "`tjs update-tobase-map` is refused): two listings "
                 "of one share are joined only by your own ticker.map "
                 "lines, the transfer journal (US-XLIST-01) or a .tt "
                 "JOURNAL line, and X.V and X.TO stay two spellings. "
                 "Planned: the same master's share-class groups become "
                 "the substantially-identical groups the wash-sale rule "
                 "(§1091) matches across listings, each lot keeping its "
                 "own listing and basis."),
            Rule(R.US_BASIS_07,
                 "Accounts typed \"sheltered\" (an IRA, Roth IRA, "
                 "401(k)...) are tracked but kept out of the filing "
                 "totals (Form 8949, `sum`, the carryover); for the "
                 "wash-sale rule they count (US-WASH-04, US-WASH-11)."),
            Rule(R.US_BASIS_09,
                 "A Canadian registered plan held by a US filer: the "
                 "Canada-US treaty (Art. XVIII(7)) defers US tax only on "
                 "a retirement plan, an RRSP or RRIF and their locked-in "
                 "forms (LIRA, LIF ...; automatic under Rev. Proc. "
                 "2014-55): such a plan is a sheltered account. A TFSA, "
                 "RESP, RDSP or FHSA has no US deferral and is taxed like "
                 "an ordinary account (type = \"taxable\"). A Questrade "
                 "export whose Account Type names one is a taxable "
                 "account to the parse's taxable-versus-registered "
                 "check: it may share a taxable account's folder (beside "
                 "the margin account, with combined_broker_accounts = "
                 "true), and in a sheltered account's folder it is an "
                 "ATTENTION line, as a margin account's would be. A "
                 "retirement plan's rows in a taxable folder are treated "
                 "as in Canada: refused beside a taxable account's, an "
                 "ATTENTION line alone. The foreign-trust and PFIC reporting such "
                 "a plan can need (Forms 3520, 8621) is not covered."),
            Rule(R.US_BASIS_05,
                 "A transfer into a taxable account stops the run until "
                 "the original purchase is declared (.tt ACQUIRED line). "
                 "With transfers = false (the default) a move between two "
                 "of your own taxable accounts is not a sale: the run "
                 "pairs its out and in rows by the one pairing that also "
                 "decides which transfer-ins came from outside your books "
                 "(US-BASIS-TRANSFER-BV: one security, the same quantity "
                 "and the closest date first, within 10 days, a delivery "
                 "in parts taking each part; or the in row 11 to 45 days "
                 "after an out row of the same quantity when neither has "
                 "another candidate, said with both dates; "
                 "coins by the crypto-sends pairing, US-CRYPTO-05) and the "
                 "sending account's lots, first in first out, go to the "
                 "receiving account with their basis and purchase dates "
                 "(holding period). A pairing that takes part of a row "
                 "(the quantities do not pair: the rest is a transfer-out "
                 "or an arrival of its own), or a move larger than the "
                 "lots the sender holds, is said ATTENTION (--strict "
                 "stops); shares the sender did not hold are then "
                 "reported by hand. Shares moved into an account that "
                 "is short the security close that short first, on the "
                 "move's date at their own basis: a cover row (Form "
                 "8949), named in a Warning on every run, and only the "
                 "rest move as lots. The delivered lot supplies the default "
                 "term, overridden by the taxable-lot section 1233 quantities "
                 "and holding-period restarts in US-HOLD-01. Form 8949 shows "
                 "the delivered lot's acquisition date. Units the sender did not hold close what "
                 "is left of the short at an unknown cost (a row for "
                 "manual reporting, the sender short by them); a loss on "
                 "it is under the wash-sale rule like any cover's; "
                 "delivered shares bought inside another account's loss "
                 "window still replace that loss, the add on the "
                 "cover's row (US-WASH-22); a constructive sale while "
                 "the account held both (§1259) is not modelled. A pair a .tt NOTOWN line undoes "
                 "(US-BASIS-TRANSFER-BV) moves no lots."),
            Rule(R.US_BASIS_TRANSFER_BV,
                 "A broker's transfer rows in a taxable account are kept "
                 "out of the books. Shares that arrive from outside your "
                 "books (a transfer-in no transfer-out of yours cancels: "
                 "the same security after ticker.map and the listings "
                 "the run joins by their transfer journal, the same "
                 "quantity "
                 "and closest date first, within 10 days, across your "
                 "taxable accounts, or in one account another listing of "
                 "the same root — ZZQ.TO / ZZQ.US — within 3 days, a "
                 "listing journal, or 11 to 45 days before it a "
                 "transfer-out of the same security and quantity in "
                 "another of your taxable accounts when neither has "
                 "another candidate: a slower move of your own, its lots "
                 "carried (US-BASIS-05); a transfer-out of another "
                 "security, a later one, one further away, or one an "
                 "in-kind move pairs with a registered account's "
                 "transfer-in (booked or not) cancels nothing, and an "
                 "earlier one nothing paired is named on the arrival's "
                 "ATTENTION line; a transfer-in an in-kind move pairs "
                 "with a registered account's transfer-out, booked or "
                 "not, is that move's, never such an arrival) take the "
                 "basis the "
                 "broker states on the row (Questrade, RBC) as the "
                 "carryover basis of one lot dated the arrival, said as "
                 "ATTENTION: its holding period starts on the arrival "
                 "date, not the original purchase (§1223 tacking is not "
                 "applied), so enter the original lots with their "
                 "purchase dates for long-term treatment. A transfer "
                 "VALUE that is a market value (IB) is never a basis, "
                 "and a stated book value of 0 is none either (never a "
                 "$0 lot): those shares stay out with no basis, said as "
                 "ATTENTION. A .tt purchase of the security in that "
                 "account dated on or before the arrival — the .tt SPLIT "
                 "lines before the arrival replayed, a .tt sale before it "
                 "(an earlier day, or earlier on the day by its time) consumed, and a move of your own out of the account before the arrival's day too, for the units no broker row accounts for (a move of your own back in is no such row: its units stand beside the spent purchase; unless units arrive in the account from outside it within 45 days after that move, this arrival included: a transfer row can post that late) "
                 "— for all its units, or a .tt OPENING "
                 "cost=unknown line for it, covers it instead. .tt "
                 "purchases for some of the units cover nothing: the "
                 "arrival is said as ATTENTION and NOT booked until the "
                 "rest is declared. The arrival is not a §1091 "
                 "replacement. A .tt NOTOWN line in the receiving "
                 "account's folder undoes one such pairing — the two "
                 "legs of the same units, within 10 days or the slower "
                 "kind — and never makes one: the transfer-in is then an "
                 "arrival from outside your books, the transfer-out an "
                 "ordinary one, and no lots move (US-BASIS-05)."),
            Rule(R.US_DIST_01,
                 "[[distributions]] (taxjson.toml): a non-cash distribution "
                 "(a reinvested capital-gain distribution, a late return-of-capital "
                 "factor) becomes a basis adjustment sized on the shares "
                 "held on its record date — the settled position, each "
                 "ticker's own shares — and booked on those lots only: "
                 "each open lot settled by the record date takes its "
                 "shares' part, whatever its purchase date; a purchase "
                 "straddling the record date (traded on or before it, "
                 "settling after it) is not the holder's and takes none; "
                 "the lot of a sale straddling it is still the holder's "
                 "and takes its part. When trades between such a sale and "
                 "the record date make that placement impossible, taxjson "
                 "warns (ATTENTION) which lots to check. The per-share "
                 "amount is in the project's "
                 "base currency (a US-listed fund's USD factor is "
                 "converted by the user first). Its "
                 "income is on Form 1099-DIV; taxjson does not count it. "
                 "A return-of-capital row warns when the book already has "
                 "that ROC or still counts its cash as a dividend."),
            Rule(R.US_DIST_02,
                 "An RBC \"NOTIONAL DISTRIBUTION ADJUSTMENT TO BOOK COST\" "
                 "row raises the basis by its amount (a reinvested "
                 "distribution); the distribution itself is income on Form "
                 "1099-DIV and is NOT counted — the parse warns."),
            Rule(R.US_DIST_03,
                 "A reinvested cash dividend (DRIP: Questrade REI, RBC REI "
                 "or \"Reinvest @\") is the income row plus a purchase of "
                 "the new shares at the amount reinvested — their basis, "
                 "and a purchase for the wash-sale rule."),
            Rule(R.US_ROC_01,
                 "A return of capital (nondividend distribution, "
                 "§301(c)(2)) lowers the basis of the shares held, pro rata "
                 "over the open lots, for every issuer wherever it is "
                 "resident — Canada's foreign-issuer rule never applies "
                 "(`roc-sum` totals it against Form 1099-DIV box 3)."),
            Rule(R.US_ROC_02,
                 "The part beyond a lot's basis is a capital gain in the "
                 "year received (§301(c)(3)), short- or long-term by that "
                 "lot's holding period; the basis stays at zero (never "
                 "below, however small the excess). One row per "
                 "acquisition; parts under half a cent are pooled by "
                 "term, dated their earliest lot.",
                 cont=True),
            Rule(R.US_ROC_03,
                 "Received with no shares held, it is not applied: taxjson "
                 "warns, and you report it by hand.", cont=True),
            Rule(R.US_ROC_04,
                 "A basis increase (a notional distribution) with no long "
                 "shares held — after a full sale, or while short — is not "
                 "applied either: taxjson warns on the console (ATTENTION) "
                 "and you adjust the sale by hand."),
            Rule(R.US_BASIS_04,
                 "Shares sold with no purchase in your files (bought "
                 "before the data starts) are opened at an unknown basis "
                 "by a dated line `OPENING <date> <SYMBOL> <qty> "
                 "cost=unknown` in the account's .tt files (written by "
                 "`find-missing-history --write-missing-history`; with "
                 "exports shared by every year, one record for every "
                 "year; the older missing_history.json is no longer "
                 "read — `tjs migrate` converts it). Sales that draw "
                 "on them (FIFO: the opening lot first) have an unknown "
                 "basis — they are listed for manual reporting and left "
                 "out of the totals. The line opens its quantity on its "
                 "date (on the symbol the units carried that day), never "
                 "sized from the rows, and its units are held even when "
                 "no later row trades them (a holding kept, or one that "
                 "only pays income). Options opened this way and "
                 "exercised or assigned pass the unknown basis on: the "
                 "shares they deliver have an unknown basis too (their "
                 "sale is listed for manual reporting), and the sale an "
                 "exercised put or an assigned call makes is listed the "
                 "same way. Its symbol goes through ticker.map "
                 "and tobase.map as the rows do: the base-currency books "
                 "pool it with its TOBASE target, the native-currency "
                 "views keep the listing they trade. A position that goes "
                 "short again once the opening is used up, or before the "
                 "line's date, is flagged, and so is a line whose rows "
                 "never go short without it (its purchase is in the books "
                 "now: it still opens its units until it is deleted). A "
                 "negative <qty> declares a short sold before the data, "
                 "its proceeds unknown: the buys that close it (FIFO, the "
                 "opening lot first) are listed for manual reporting and "
                 "add no long. `--write-missing-history` drafts that line "
                 "for a buy the broker codes as closing (IB code C, RBC "
                 "COVER SHORT.) with no short held. " + _US_CLOSE_EVIDENCE + "A "
                 "loss within 30 days "
                 "(trade dates) of such a sale, or such a sale at a loss "
                 "with a purchase in that window, is flagged for a manual "
                 "wash-sale check (not for crypto accounts)."),
            Rule(R.US_BASIS_08,
                 "A broker's own figure for such shares — IB's Basis on a "
                 "sale it codes closing, with its Closed Lots when the "
                 "statement lists them, or the book value a transfer-in "
                 "states (Questrade, RBC) — is evidence, never booked. `find-missing-history "
                 "--write-purchases` drafts it as .tt purchase lines in a "
                 "file the run does not read (inputs/<account>/"
                 "purchases_draft.tt.txt): one line per lot IB lists, with "
                 "its purchase date and cost (that lot's basis and holding "
                 "period); without lot detail one line whose purchase date "
                 "is a placeholder the run refuses until you fill it in, "
                 "since the holding period needs the real date. A line "
                 "you keep (renamed to .tt) is your own statement of the "
                 "basis."),
            Rule(R.US_OPEN_01,
                 "An opening balance (`tjs opening`, a .tt OPENING "
                 "line from a broker's positions report) is one line per "
                 "lot with the lot's real purchase date: the lot's basis "
                 "is the report's cost, its holding period (US-HOLD-01) "
                 "runs from that date and FIFO places it there. A line "
                 "without a lot date stops the run. It is not a purchase "
                 "on the snapshot day: never a wash-sale replacement; a "
                 "lot whose own date falls within 30 days of a loss is "
                 "flagged for a manual check (that purchase was real)."),
            Rule(R.US_OPEN_02,
                 "Its cost is in US dollars: a lot in another currency "
                 "stops the run (its basis is the dollar cost on its own "
                 "purchase date — enter it converted).", cont=True),
            Rule(R.US_OPEN_03,
                 "The snapshot replaces the account's earlier history of its symbols: the "
                 "account's other trade, transfer, split and basis-adjustment rows of a "
                 "snapshot symbol (or of one renamed into it on or after the row's own date, "
                 "whichever account's books carry the rename: a ticker reused after its rename "
                 "is another holding and keeps its rows) dated on or before the snapshot day "
                 "are left out of the books (income rows stay; other symbols and other "
                 "accounts keep theirs), so no share is counted twice. A `.tt` line `OPENING "
                 "<date> <SYMBOL> <qty> cost=unknown` dated on or before the snapshot day is "
                 "such a row: the snapshot replaces it, nothing is opened at an unknown cost, "
                 "and the run names the line as ATTENTION (a line one pass would replace and "
                 "another open stops the run, naming the line, both readings and the remedy: "
                 "only another account's rename row ties it to the snapshot, so the books that "
                 "pool the accounts replace it and the account's own books cannot; the "
                 "`RENAME` line the refusal prints, in that account's .tt file, or deleting "
                 "the line, settles it; and a buy of the tax year that the snapshot's units do "
                 "not account for once the line's are taken off stops the run as inconsistent "
                 "input). A sale of the tax year among them (on tax_date = \"trade\" by its "
                 "trade date: one traded Dec 31 that settles in January is the year before's), "
                 "or a buy of the tax year that closes a short position (a cover, read from "
                 "the position walked back from the snapshot's, undoing each split of the "
                 "security once whichever account's rows carry it), stops the run, and so does "
                 "a return of capital of the tax year among them that may have gone beyond the "
                 "basis (a §301(c)(3) gain of its year, US-ROC-02, that the snapshot's cost "
                 "cannot carry): one received with no shares held, one that left the "
                 "position's cost — walked back from the snapshot's — at nil or unknown, or "
                 "one received while a snapshot lot bought on or before it has a nil basis "
                 "(each lot takes its own share of a return of capital). A taxjson.toml "
                 "[[distributions]] return of capital dated before the snapshot is not applied "
                 "(the snapshot's cost stands for it) and is named as ATTENTION; one dated on "
                 "the snapshot day itself is applied on top of the snapshot's cost (a year-end "
                 "statement's book cost often does not carry it yet) and said in a NOTE, to be "
                 "removed if the statement's cost does. An option exercised or assigned on or "
                 "before the snapshot day into a snapshot symbol, its share leg left out, adds "
                 "its premium to nothing: the snapshot's cost holds it (Pub. 550). One symbol "
                 "has one snapshot date per account."
                 " When a replaced plain trade and a retained trade after the snapshot "
                 "both match the delivery at the strike, the run stops as ambiguous. Write"
                 " the actual share delivery as ASSIGN and include its premium in the "
                 "snapshot's cost only if that delivery preceded the snapshot; a marked "
                 "later delivery receives the premium itself.", cont=True),
            Rule(R.US_STKDIV_01,
                 "A stock dividend is not income (§305(a)): the basis of "
                 "the shares entitled to it — the lots bought before the "
                 "ex-dividend date (with only a record date, before it; "
                 "Pub. 550, \"Stock bought at various times\") — is "
                 "spread over those shares and the new ones (§307), the "
                 "new shares keep those lots' purchase dates (§1223(5)), "
                 "a lot bought after the entitlement date keeps its own "
                 "basis, and the new shares are not a purchase for the "
                 "wash-sale rule (nor a \"recent buy\" in the wash "
                 "radar, sell-check, buy-check or harvest); a purchase "
                 "they are paid on, in any of your accounts, then "
                 "replaces a loss share for share in the new units, as "
                 "after a split."),
            Rule(R.US_STKDIV_05,
                 "Shares entitled to it but sold on or after the "
                 "ex-dividend (or record) date, before the pay date, "
                 "keep their part of the new shares: that sale's cost "
                 "gives up its share of the spread basis, which the new "
                 "shares paid on them carry, with the sold lot's "
                 "purchase dates. Such a sale is counted in the pay "
                 "date's shares through a split in between, and found "
                 "under the ticker a rename in between replaced. A sale "
                 "in an earlier year, or one the "
                 "wash-sale rule touched, is left as booked: its new "
                 "shares are booked at $0 and an ATTENTION line names "
                 "the amount to move by hand." + _US_STKDIV_EXCHANGED, cont=True),
            Rule(R.US_STKDIV_04,
                 "A broker's stock-dividend row carries no record or "
                 "ex-dividend date: the lots held on the pay date are "
                 "taken as entitled. When multiple lots are held and one was bought "
                 "within the 90 days before the pay date a warning names "
                 "it as the open question (a JSON book's row can carry "
                 "ex_date / record_date).", cont=True),
            Rule(R.US_STKDIV_02,
                 "A taxable stock dividend (§305(b), e.g. one with a cash "
                 "option) is not detected: enter it by hand. Shares of "
                 "ANOTHER security (another class) paid as a stock "
                 "dividend are not booked: the parse says UNBOOKED; enter "
                 "them and the §307 basis split by hand.", cont=True),
            Rule(R.US_STKDIV_03,
                 "Received with no shares held (history missing, or sold "
                 "before the pay date with no ex-dividend or record date "
                 "on the row), the new shares are booked as a $0 "
                 "purchase with a warning — still not a wash-sale "
                 "replacement: add the missing history (or adjust the "
                 "sold lots) so §307 can spread the basis.", cont=True),
            Rule(R.US_STKDIV_06, _US_STKDIV_SHORT, cont=True),
        ]),
        ("Wash sales (§1091)", [
            Rule(R.US_WASH_01,
                 "A loss is disallowed when the same security is bought "
                 "within 30 days before or after the sale (counted on "
                 "trade dates, whatever tax_date says, except the stock-short "
                 "closing dates described in US-WASH-05),"),
            Rule(R.US_WASH_04,
                 "in any of your accounts, IRAs included;", cont=True),
            Rule(R.US_WASH_02, "share for share;", cont=True),
            Rule(R.US_WASH_03,
                 "the identical option is a replacement too.", cont=True),
            Rule(R.US_WASH_05,
                 "Re-shorting after a short-cover loss also counts. For an ordinary "
                 "stock cover, the 61-day window centers on recorded delivery "
                 "(the settlement date for a cash cover). When shares held at the "
                 "short's opening are later delivered to close it, the window "
                 "instead centers on that opening under Reg. §1.1091-1(g); "
                 "qualifying purchases and re-shorts compete in acquisition order. "
                 "The delivered acquisition and the original short do not replace "
                 "their own loss. The window date does not change realization or "
                 "the delivered property's acquisition date. Written-option "
                 "closures keep their trade-date window. A loss whose original "
                 "same-day purchase and short entry have unknown or equal times "
                 "requires actual execution evidence or manual reconciliation.",
                 cont=True),
            Rule(R.US_WASH_06, "There is no still-held test,", cont=True),
            Rule(R.US_WASH_17,
                 "but shares (or shorts) closed by the same sale (or cover) — one row, or "
                 "the same-second fills of one order — never replace each other's losses. "
                 "Retained shares of the same original long purchase (one row, or one "
                 "order's same-second fills) do not replace its own partial sale (Rev. "
                 "Rul. 56-602); a separate qualifying acquisition still can,", cont=True),
            Rule(R.US_WASH_21,
                 "and a separate purchase in the account that sells at the loss "
                 "replaces only with the shares of it still unsold at the "
                 "loss: shares sold (first in, first out) before the loss "
                 "no longer wash it — unlike an IRA purchase (US-WASH-11) "
                 "or one in another of your taxable accounts "
                 "(US-WASH-22) —",
                 cont=True),
            Rule(R.US_WASH_07,
                 "and look-alike securities are not detected (two "
                 "listings of one security that the books keep apart are "
                 "flagged: US-XLIST-04).", cont=True),
            Rule(R.US_WASH_08,
                 "Matching across accounts needs a full `tjs run` "
                 "(not `--account`)."),
            Rule(R.US_WASH_20,
                 "Replacements are matched in the order acquired (Reg. "
                 "§1.1091-1(c)): the earliest purchase in the window first, "
                 "before or after the sale alike, and losses in the order "
                 "sold, so an earlier loss takes a shared replacement "
                 "first. Purchases at the same moment go to your taxable "
                 "accounts first, then IRAs, then affiliated accounts, "
                 "then by the accounts' names in alphabetical order (one "
                 "account's rows in the export's row order), never by the "
                 "order of the accounts in taxjson.toml. Competing long losses "
                 "across accounts with mixed known and unknown execution "
                 "times and an actual wash denial stop for actual timing "
                 "evidence or manual review; no ordering is invented."
                 " When same-day long-loss sales have no known execution order, their "
                 "individual lots compete in original acquisition order (Reg. "
                 "§1.1091-1(b)); actual known execution times retain priority.",
                 cont=True),
            Rule(R.US_WASH_09,
                 "The disallowed loss is added to the replacement lot's "
                 "basis (a lot a later rename or merger carries into the "
                 "loss's symbol keeps it)"),
            Rule(R.US_WASH_10, "and its holding period carries over.",
                 cont=True),
            Rule(R.US_WASH_11,
                 "A replacement bought in an IRA makes it permanent, even "
                 "when the IRA sold it again before your loss.",
                 cont=True),
            Rule(R.US_WASH_27,
                 "A cover's disallowed loss comes off the proceeds of the "
                 "replacement short sale, share for share (a bigger short "
                 "is split and the matched shares take it; a short sold "
                 "after the cover takes it when it is sold), so it returns "
                 "when that short is covered, at that short's own term. "
                 "ASSUMED: §1091(e) disallows the loss by \"rules similar "
                 "to\" §1091(a) and states no adjustment, and §1091(d) "
                 "speaks only of stock acquired; this applies §1091(d) by "
                 "analogy, since read literally the loss would be gone for "
                 "good. A replacement short in an IRA or an affiliated "
                 "account takes nothing in these books (US-WASH-11, "
                 "US-WASH-16).",
                 cont=True),
            Rule(R.US_WASH_22,
                 "A purchase in ANOTHER of your taxable accounts inside "
                 "the window replaces the loss even when that account "
                 "sold the shares before the loss sale (§1091 has no "
                 "still-held test), and a short sale there replaces a "
                 "cover's loss even when that account covered it before "
                 "the loss (§1091(e)): the disallowed loss is added to the "
                 "basis of those shares, so that earlier sale's gain "
                 "falls by it, and the loss shares' holding period "
                 "carries over to them (a short sale: it comes off that "
                 "short sale's proceeds, so its cover's gain falls by "
                 "it, short-term as before) — unless that sale's own loss was "
                 "disallowed (then it is named for a manual check and not "
                 "matched). A replacement's adjusted gain remains in its "
                 "own disposition year, including a filed year "
                 "(filed/<year>.json). The filed snapshot is preserved "
                 "separately from the corrected calculation, with a "
                 "comparison and amendment-review warning (Form 1040-X). "
                 "A lock never creates a loss in a later year "
                 "(Reg. §1.461-1(a)(3)); an already correct filed record "
                 "creates no additional adjustment. Shares of the "
                 "purchase that left that account before the loss with "
                 "no sale — given up in a §356 exchange, or warrants or "
                 "options given up in an exercise — replace it too: the "
                 "disallowed loss is added to the basis of the shares "
                 "they became, share for share (the exchange's new "
                 "shares, with the loss shares' holding period; the "
                 "shares the exercise delivered, whose own holding "
                 "period stays). The gain a §356 exchange recognized on "
                 "the matched shares is recomputed on the added basis "
                 "(the boot, at most the gain realized, §356(a)(1)): "
                 "what falls comes off the exchange's row, as off an "
                 "earlier sale's, and the new shares take the rest "
                 "(§358). When that account sold any of those "
                 "before the loss, or the exercise delivered none (a "
                 "put), the loss is not matched to them; the first is "
                 "named for a manual check, with the shares and the "
                 "amount left allowed. An earlier sale or cover the "
                 "amount turns into a loss (or whose allowed loss it "
                 "grows) is tested for a wash sale of its own on that "
                 "new loss: as a loss of that row's date and account, "
                 "against what is left of the replacements in its own "
                 "61 days, in the order acquired (US-WASH-20), the "
                 "disallowed part going where any goes, and a row it "
                 "turns into a loss in turn tested the same way. It is "
                 "tested when the amount is added, once the whole sale "
                 "or cover that added it is booked, after every loss "
                 "already matched: Reg. §1.1091-1(b) and (c) take "
                 "losses in the order of the sales, but replacement "
                 "units a later-dated loss has already taken stay with "
                 "that loss (an interim; one line a run counts the rows "
                 "tested). A cover's loss is tested against short "
                 "sales, whichever side the amount came from. It never "
                 "takes shares that the later loss's own sale sold, "
                 "that sale's other lots included (a lot of it sold at "
                 "a gain does not replace the new loss, though the "
                 "same lot sold a day later, or held, would). In a "
                 "filed year the current calculation still performs this "
                 "test and preserves each row's legal year, including a "
                 "chain of adjusted rows; filed figures are comparison "
                 "evidence and do not suppress disallowance or move basis. "
                 "A filing position (ALLOWLOSS) is not read for it."),
            Rule(R.US_WASH_16,
                 "A purchase by your spouse or a corporation you control "
                 "in the window disallows the loss too, when their trades "
                 "are given (`taxjson-gains --affiliated`; in a project, "
                 "declare their account type = \"sheltered\", which also "
                 "lists it as if it were your IRA). §1091(d) adds the "
                 "loss to the basis of THEIR replacement shares, so in "
                 "your books it is reported as permanently disallowed: "
                 "give them the amount for their basis."),
            Rule(R.US_WASH_12,
                 "A long call bought in the window is flagged as a warning "
                 "only (\"option to acquire\" is not enforced by the US "
                 "engine), sized at the contract's size "
                 "(100 shares for a standard equity option — ASSUMED, and "
                 "noted once per root, when a non-IB export does not state "
                 "it; a mini's 10 when the row's own amount shows it; a "
                 "ticker.map `MULT ROOT N` line overrides), each contract "
                 "flagged against one loss's shares only, and only "
                 "against the loss shares no share purchase replaced (a "
                 "loss replaced in full is not flagged); a buy that "
                 "closes a written call is not an acquisition. A root "
                 "that drops the share class (SAMPLCB for SAMPLC.B) names that "
                 "class line, never a preferred, a warrant or a debt line."),
            Rule(R.US_WASH_14,
                 "A warrant or right bought in the window is flagged for a "
                 "manual wash-sale check only.", cont=True),
            Rule(R.US_WASH_15,
                 "So is a call on an adjusted option series (root + digit, "
                 "e.g. SAMPLE1) or a futures option on the loss's futures "
                 "contract, however it is spelled (a commodity future is "
                 "usually outside §1091). Nothing is disallowed for a "
                 "flag, so `tjs wash-sales` lists each one and the "
                 "checklist's wash-reviewed step stays open until you "
                 "decide them.",
                 cont=True),
            Rule(R.US_WASH_19,
                 "Not modelled: a SALE of the same stock within 30 days of "
                 "a short-cover loss (§1091(e)(1)) does not disallow it; "
                 "only re-shorting does."),
            Rule(R.US_WASH_18,
                 "A loss on a §1256 contract — a futures contract, an "
                 "option on one, or a broad-based index option (the roots "
                 "of US-OPT-04) — is never disallowed: it is marked to "
                 "market (Form 6781), outside §1091. A re-purchase in the "
                 "window is flagged for a manual check."
                 " A nondealer security future declared by SECFUT ROOT, and an option on "
                 "it, are outside section 1256 and remain subject to the wash-sale rule."),
            Rule(R.US_WASH_13,
                 "Accounts marked crypto are not subject to the wash-sale "
                 "rule."),
            (Rule(R.US_WASH_24,
                  "A retirement account's transfer in or out (one no "
                  "move between your own retirement accounts and no "
                  "zero-net journal pairs) is booked as a purchase or "
                  "sale on its date. A transfer-in inside a loss's window "
                  "stops the run until it is declared: a DECLARED "
                  "counter-TRANSFER .tt pair for a custody move, a "
                  "BUYSELL dated the true day for a purchase "
                  "(transfers_as_acquisitions = true).",
                  keys=("transfers_as_acquisitions",))
             if xfer_acq else
             Rule(R.US_WASH_23,
                  "A retirement account's transfer in or out (a rollover, "
                  "a custody move) is a move between accounts, not a "
                  "purchase or sale: it never replaces a loss, whatever "
                  "trades sit near it. One warning per run lists each "
                  "transfer-in inside a taxable loss's window, and each "
                  "netted move (between two retirement accounts, or a "
                  "zero-net cluster in one) with a leg inside it; a "
                  "purchase recorded as a BUYSELL is counted "
                  "(transfers_as_acquisitions = false).",
                  keys=("transfers_as_acquisitions",))),
            Rule(R.US_WASH_25,
                 "A filing position against one disallowance is yours, not "
                 "§1091's test: a .tt line `ALLOWLOSS <sale date> <symbol> "
                 "[<qty>] [settled=<date>] reason=\"...\"` in the taxable "
                 "account that sold keeps that sale's loss allowed, with no "
                 "basis addition and no holding period carried to the "
                 "replacement (no double benefit); the replacement shares "
                 "it would take stay matched to it, so every other loss's "
                 "verdict is unchanged. The line names a whole sale, a "
                 "trade day's uninterrupted sell-down in the account "
                 "whatever day each fill settles (a fill under the walk's "
                 "units neither splits nor joins it), by its trade date or "
                 "a settlement date every fill has, or by both (`settled=`: "
                 "the date is the trade date only); a date only some fills "
                 "settle on names none. A line naming no disallowed sale, "
                 "or two, or the same sale as another line, stops the run "
                 "(the units, when given, are the sale's total); each "
                 "position is a Warning on every run and listed with the "
                 "disallowance §1091 would make (`tjs sum` FILING "
                 "POSITIONS, `wash-sales` and its --explain trace, `audit`, "
                 "`wash-radar`, `carryover`, `handoff`, the checklist). On "
                 "Form 8949 (`form-export`, every format) the row is the "
                 "user's position — no code W, nothing in (g) — with a "
                 "note; when the 1099-B reports a wash-sale amount in box "
                 "1g for that sale the row differs from it, and the Form "
                 "8949 instructions for a 1099-B amount believed incorrect "
                 "apply (taxjson does not pick that code)."),
            Rule(R.US_WASH_26,
                 "Funds you declare look-alikes in ticker.map (`SIMILAR A "
                 "B [C ...]`: two or more share listings with their "
                 "suffix, never an option or a future; lines sharing a "
                 "symbol are one group, a member a GLOBAL or TOBASE line "
                 "moves is read under its booked symbol) stay separate "
                 "securities: their own lots, nothing disallowed, since "
                 "§1091 reaches substantially identical securities, which "
                 "the IRS has not defined for funds of different issuers, "
                 "and whether such a pair is one is your call. A loss on "
                 "one in a taxable account, in the tax year, with another "
                 "bought within 30 days before or after it (trade dates; "
                 "no still-held test) in any of your accounts, IRAs "
                 "included, is a Warning of every `tjs run` naming "
                 "the pair, the dates and the line (`--strict` never "
                 "stops for it), written to work/similar.state and listed "
                 "by the checklist's wash-reviewed step as a manual "
                 "decision; `buy-check` and `sell-check` add a caveat "
                 "line (SAFE*, never UNSAFE) when a similar fund was sold "
                 "at a loss, or bought, inside the window; `rebuy` names "
                 "the similar listings a buy of which is flagged, not "
                 "counted; `wash-radar` lists each group's statuses."),
        ]),
        ("In-kind moves to and from retirement accounts", [
            Rule(R.US_INKIND_01,
                 "An IRA, Roth IRA, 401(k), HSA or 529 takes contributions "
                 "in cash only: a transfer of shares from a taxable account "
                 "into one (the run pairs a taxable account's transfer-out "
                 "with a retirement account's transfer-in of the same "
                 "security and quantity within 10 days, across brokers) "
                 "is a likely error — warned about, NOT booked: the shares "
                 "stay in the taxable books (`run --strict` stops). Legs "
                 "of the same kind pair first across the project, so a "
                 "move between two taxable or two retirement accounts "
                 "stays a move of your own whatever the gap; a taxable leg "
                 "and a retirement leg pair only when neither has another "
                 "plausible partner, else the pair is listed NOT booked as "
                 "ambiguous (`run --strict` stops) until a .tt `INKIND` "
                 "line declares it, or `INKIND <date> <symbol> <qty> "
                 "plan=own` declares the row a move of your own. Legs "
                 "further apart (the in leg 11 to 45 days after the out "
                 "leg, neither with another candidate) are listed NOT "
                 "booked until an `INKIND` line declares them."),
            Rule(R.US_INKIND_02,
                 "A distribution in kind from a retirement account is an "
                 "acquisition by the taxable account at fair market value "
                 "on the distribution date: its basis, and its holding "
                 "period starts then; a §1091 replacement like any "
                 "purchase. The taxable amount is on Form 1099-R: the "
                 "warning says so; the books do not book the income."),
            Rule(R.US_INKIND_03,
                 "The fair market value, in order: a .tt `INKIND` line in "
                 "the taxable account's folder; the market value the "
                 "broker states on the transfer row (IB's Transfers "
                 "`Market Value`); "
                 "else Yahoo's close on the date (or the last one before "
                 "it), marked ESTIMATED (split-adjusted), in the currency "
                 "Yahoo names (pence, cents and agorot converted to "
                 "pounds, rand and shekels; on a market that quotes in "
                 "them — .L, .JO, .TA — a close that names no unit, or a "
                 "unit taxjson does not know, is not used). With "
                 "TAXJSON_OFFLINE and no cached close the run stops and "
                 "names the INKIND line to add. One warning per run lists "
                 "each move, its value and its source."),
        ]),
        ("Corporate actions (elections in the account's elections.json)", [
            Rule(R.US_CORP_01,
                 "Splits and consolidations scale the quantity; the basis "
                 "and purchase dates are unchanged."),
            Rule(R.US_CORP_02, "Name changes carry the lots automatically.",
                 cont=True),
            Rule(R.US_CORP_13,
                 "One split reported by several sources (two brokers, a "
                 ".tt line next to the broker's row) at the same ratio, "
                 "on dates within a week, is ONE event, applied once on "
                 "the earliest date — in the gains, in the shares held on "
                 "a [[distributions]] record date, and in a trade executed "
                 "before the split and settling after it (re-denominated "
                 "through the ratio once); a note says it was booked on "
                 "two dates." + _SPLIT_OTHER_READING),
            Rule(R.US_CORP_14,
                 "A merger whose accounts received different whole-share "
                 "ratios (12 old shares became 12 new, 40 became 42) "
                 "applies each account's own ratio to that account's "
                 "lots (basis is per account): each lands on exactly "
                 "the shares its broker delivered, basis and purchase "
                 "dates unchanged."
                 " A replacement's quantity follows its own security lineage: a merger "
                 "ratio changes shares of the merging company, not shares already held in "
                 "the surviving company. Known intraday event times place purchases "
                 "and losses on the appropriate side of a conversion. Missing or equal "
                 "times that change wash-matching quantities stop for actual timing "
                 "evidence or manual review; another account's ratio does not leak "
                 "into this account's lots. Interleaved or future custody moves "
                 "that leave the applicable account-specific conversion unresolved "
                 "require manual review when that choice changes quantities.", cont=True),
            Rule(R.US_CORP_03,
                 "Mergers: taxable_exchange (§1001: old shares sold at "
                 "FMV; new shares cost FMV),"),
            Rule(R.US_CORP_04,
                 "reorg_368 (all-stock §368(a) reorganization: basis "
                 "carries over, §358, and the holding period tacks, "
                 "§1223(1); tax-free by law when it qualifies, and only a "
                 "significant holder ("
                 + _corp().us_significant_holder_test()
                 + ") attaches the Reg. §1.368-3 statement),", cont=True),
            Rule(R.US_CORP_05,
                 "or reorg_368_boot (§356, per lot of old shares — Reg. "
                 "§1.356-1(b): each lot's gain is its share of the new "
                 "shares' value and the cash less its basis, recognised "
                 "up to its share of the cash, a loss never; its new "
                 "shares' basis = its basis - its cash + its gain, and "
                 "they keep its purchase date (§1223(1)); the new shares "
                 "are not a purchase for the wash-sale rule).",
                 cont=True),
            Rule(R.US_CORP_09,
                 "Cash in lieu of a fractional share is a sale of the "
                 "fraction for the cash (Questrade books the fraction at "
                 "$0 the same day first); FIFO takes the units sold from "
                 "the oldest lot, with its basis and holding period."),
            Rule(R.US_CORP_10,
                 "A merger paid wholly in cash (IB \"Merged(Acquisition) "
                 "FOR USD 30.00 PER SHARE\") is a sale of the shares at "
                 "the cash proceeds;", cont=True),
            Rule(R.US_CORP_11,
                 "one paying shares AND cash is not booked from the "
                 "export: it stops the run as an UNSUPPORTED event to "
                 "enter by hand (.tt lines, e.g. per reorg_368_boot's "
                 "§356 rule).", cont=True),
            Rule(R.US_CORP_06,
                 "Spin-offs: taxable_distribution_301 (a §301 "
                 "distribution: income at FMV, paid by the parent, which "
                 "is also the new shares' cost; a fraction the broker "
                 "pays in cash on a row of its own is part of it: income "
                 "at the same FMV, received with the whole shares and "
                 "sold for the cash)"),
            Rule(R.US_CORP_07,
                 "or tax_free_355 (§355: the basis moved to the spin-off "
                 "is the US-dollar amount you give, per the company's "
                 "Form 8937, booked exactly even on a non-US listing; "
                 "§358(b). Entitled parent lots already sold between an explicit "
                 "ex-date and payment share the allocation: their sale basis "
                 "falls and their child lots retain the original holding "
                 "period. A record-date count identifying those sold and "
                 "held shares has the same effect. A sold entitled lot with "
                 "wash adjustments or unknown basis requires manual "
                 "reconciliation; the automatic allocation stops. "
                 "Every parent lot gives up the same fraction of "
                 "its own basis (Reg. §1.358-2) — when the broker states "
                 "a record date (Questrade's and RBC's REC) and the "
                 "shares it paid on (ON n SHS) agree with those held "
                 "before it, only the lots bought before it, a later "
                 "purchase keeping its own basis and date; when they "
                 "agree with the shares held on the pay date, a purchase "
                 "after the record date came with a due bill (ex-date "
                 "after the pay date) and every lot shares it; with "
                 "neither, or no lot left from before the date, every "
                 "lot held shares it and an ATTENTION line says so — and "
                 "each parent block "
                 "gets its block of spun-off shares with that basis and "
                 "the block's purchase date — the holding period tacks, "
                 "§1223(1), also when no basis moves (a $0 allocation, "
                 "or a parent whose basis is zero: the blocks are at "
                 "$0). It never books a gain: an amount beyond the "
                 "parent's basis is capped at it, with an ATTENTION line. "
                 "The spun-off shares are not a purchase for the "
                 "wash-sale rule. Only a significant distributee (the "
                 "same test) attaches the Reg. §1.355-5 statement).",
                 cont=True),
            Rule(R.US_CORP_08,
                 "ignore skips broker noise only; on a real event it "
                 "leaves the books wrong."),
            _sheltered_corp_rule(
                R.US_CORP_12, _sheltered_elections(s),
                "a tax-advantaged account (IRA, Roth IRA, 401(k), HSA, "
                "529 ...)", "wash-sale rule (§1091)",
                "The spun-off shares are held from the distribution date "
                "but are not a purchase for the wash-sale rule, as under "
                "tax_free_355 (most spin-offs are tax-free under §355); an "
                "explicit taxable_distribution_301 election makes them "
                "one."),
        ]),
        ("Income", [
            Rule(R.US_INC_01,
                 "A payment in lieu of a dividend (a substitute payment) "
                 "is ordinary, non-qualified income (its own entry, never "
                 "a basis reduction), whoever the issuer or the dealer. "
                 "Form 1099-MISC / 1099-DIV is authoritative."),
            Rule(R.US_INC_04,
                 "Dividend compensation you PAY on a short sale (a "
                 "negative payment in lieu while the short is open) is "
                 "no income reduction. On a short sale closed on or "
                 "before the 45th day after it was made it is added to "
                 "the cover's cost (§263(h)(1)): every share of that "
                 "account's short open over the ex-dividend date shares "
                 "it by quantity — sold short before the ex-date and "
                 "not covered before it, covered later or still open; a "
                 "short sold on or after the ex-date owes none. The "
                 "ex-date is the one the payment's row states (IB's "
                 "dividend accruals, a .tt line's `ex=`); a row that "
                 "states none is keyed to its pay date (every share "
                 "short on that day, one sold that day too): said for "
                 "the payment when the account sold short or covered "
                 "the security in the 60 days before it, else in one "
                 "line a run with the count. An ex-date after the pay "
                 "date, or unreadable, is ignored with a Warning. A "
                 "payment whose ex-date no short was open over, charged "
                 "while the account was short on the pay date, stays "
                 "compensation paid on a short (no cover's cost, no "
                 "income reduction), with a Warning to check the row. "
                 "The part on "
                 "shares closed within 45 days is in the cover's cost "
                 "before the wash-sale test, so a loss it makes can be "
                 "a wash sale (§1091). A part on a short still open at "
                 "the last row and inside its 45 days is not settled: "
                 "the run, sum's readiness and the checklist say so. "
                 "The rest is deductible only as investment "
                 "interest on Schedule A (Form 4952) when you itemize: "
                 "the estimate takes the standard deduction and does "
                 "not subtract it, even netted against a payment "
                 "received on the same security, and says so. An "
                 "extraordinary dividend's one-year period (§263(h)(2)) "
                 "is not modelled."
                 " For an ordinary buy-to-cover, days after the covering purchase "
                 "do not extend the 45-day count: its contractual obligation to buy "
                 "suspends counting (§263(h)(4)). Earlier identical holdings or "
                 "options can also suspend counting; those broader cases are not "
                 "fully modelled."
                 " A cover made by delivering previously held shares uses the short sale's"
                 " opening date for this test and for determining which short owed the "
                 "payment; the acquisition date of the delivered property remains separate"
                 " for Form 8949.", cont=True),
            Rule(R.US_INC_02,
                 "For a cash-method taxpayer, staking rewards enter "
                 "gross ordinary income at US-dollar fair value when "
                 "the taxpayer gains dominion and control (can sell, "
                 "exchange or otherwise dispose of them), including "
                 "through an exchange (IRS Rev. Rul. 2023-14). The "
                 "acquired coins take fair-value basis. Imports use "
                 "the credited timestamp in `local_timezone`, with "
                 "the run's prices and rates; check that it represents "
                 "dominion and control. Later disposal is separate."),
            Rule(R.US_INC_STAKING,
                 "Custodial staking import assumption: Coinbase uses "
                 "Subtotal (or quantity times price) and Kraken nets "
                 "same-asset commission from received units, income "
                 "and basis, without a second fee sale or deduction. "
                 "For a Kraken reward, a fee in "
                 "another asset or fiat leaves gross acquired units "
                 "and basis (a stablecoin's at its par, US-CRYPTO-02), "
                 "nets the fee from booked income (a fiat reward's "
                 "income stays in its own currency, the fee converted "
                 "at the rate the export's USD value implies), and "
                 "disposes of a separately paid fee coin. "
                 "This shared parser convention does not determine "
                 "US gross-income entitlement or fee deductibility: "
                 "Rev. Rul. 2023-14 does not decide transaction fees. "
                 "Check the applicable contract and dominion/control; "
                 "gross income plus a separate expense is not modeled. "
                 "Do not deduct a netted fee again."),
            Rule(R.US_INC_03,
                 "Dividends are booked gross; withholding tax is its own "
                 "TAX row (a foreign tax credit is not computed)."),
        ]),
        ("Crypto", [
            Rule(R.US_CRYPTO_01,
                 "Each coin is its own property. A coin-for-coin trade is "
                 "a sale of one and a purchase of the other at fair "
                 "value. Kraken's wallet suffixes (DOT.S and the "
                 ".M/.F/.B/.P/.HOLD suffixes) and its bonded-staking codes "
                 "(<COIN><two-digit lock period>.S, e.g. DOT28.S, when the "
                 "coin itself is in the same export; otherwise noted with "
                 "the line to add) name the same coin as the bare code, "
                 "so a 1:1 swap between them is not a sale. Kraken's "
                 "legacy codes (XXBT, XETH, XDG ...) are the common "
                 "tickers (market data, taxjson/data/markets.toml). "
                 "Any other code is a coin of its own unless the "
                 "project's ticker.map folds it with a `GLOBAL CODE COIN` "
                 "line between bare codes, which the Coinbase and Kraken "
                 "parsers apply before they read a row (a staked or "
                 "wrapped code such as ETH2 — taxjson ships no such fold; "
                 "a 1:1 swap between ETH and ETH2 without it is a sale, "
                 "noted once with the line to add)."
                 " For Coinbase coin-for-coin Convert rows from 2025-01-01, a stated cash "
                 "fee reduces the disposed coin's proceeds; the acquired coin's basis is "
                 "its pre-fee fair value (Treas. Reg. §1.1001-7(b)(2)(ii), §1.1012-1(h)). "
                 "The fee is counted once. Before 2025 the existing import convention adds"
                 " that cash fee to acquired basis."),
            Rule(R.US_CRYPTO_06,
                 "So is Coinbase's ETH2 (its staked ETH) under `GLOBAL "
                 "ETH2 ETH`: it is booked as ETH, and a \"Converted ETH "
                 "to ETH2\" row is not a sale (unequal quantities stop "
                 "the parse).", cont=True),
            Rule(R.US_CRYPTO_07,
                 "A Kraken dust sweep (several coins converted at once "
                 "into one receipt) is a sale of each coin: the receipt "
                 "is split over them by the export's amountusd, or "
                 "equally when the export has none (the parse says "
                 "which; a US-dollar leg with no amountusd is its own "
                 "amount). A foreign-currency leg of a sweep (CAD) is "
                 "cash, not a sale: its share of the receipt is a "
                 "currency conversion. A coin leg under 1e-09 units "
                 "(Kraken writes amounts to ten decimals) is left out "
                 "only when its value is negligible too: its own "
                 "amountusd (when the export has one) and the share of "
                 "the other side it would take are each at most 0.01 USD "
                 "(a one-for-one trade: both sides at most 0.01 USD). It "
                 "is then the disposition (or acquisition) of a "
                 "negligible amount: its share of the receipt goes to "
                 "the sweep's other legs by amountusd, and spent coins "
                 "stay in the lots as a residue (folded into the sale "
                 "that closes the lot, US-CRYPTO-08); when every coin leg "
                 "is that small no sale is booked. The parse names each "
                 "such leg (coin, amount — a received leg net of its fee "
                 "— and USD value) once per trade. A leg that small worth "
                 "more, or whose value is unknown, is refused with the "
                 "file, the masked refid, the coin and the date, never "
                 "dropped; so is a spend or receive row of amount 0. A "
                 "Kraken coin fee or reward under 1e-09 units is left out "
                 "only when its feeusd/amountusd is missing or at most "
                 "0.01 USD, else refused.", cont=True),
            Rule(R.US_CRYPTO_RENAME,
                 "A ticker change of a coin (the same token, which an "
                 "exchange now lists under a new code) is declared like a "
                 "security's: a .tt line `RENAME YYYY-MM-DD OLD NEW` in a "
                 "crypto account's .tt file. It carries the basis lots "
                 "and their holding periods from OLD to NEW on that date "
                 "(US-CRYPTO-01: each coin is its own property): no "
                 "disposition. A RENAME applies only to accounts of its "
                 "declaring account's kind — a crypto account's to the "
                 "crypto accounts, a securities account's to the "
                 "securities accounts (US-BASIS-RENAME): a security's "
                 "ticker change never moves a coin, nor a coin's a "
                 "security. A swap into a different token (a migration "
                 "to a new chain, a redenomination) is not a ticker "
                 "change: book it as the trade it is."),
            Rule(R.US_CRYPTO_08,
                 "The US engine counts less than 1e-08 units as zero: a "
                 "purchase or sale row under 1e-08 units is not booked "
                 "(its units and money are left out of the lots and Form "
                 "8949), a lot residue of at most 1e-08 units is folded "
                 "into the sale that closes the lot (its cost goes with "
                 "that sale), and a sale's excess of at most 1e-08 units "
                 "over the units held opens no position (the whole "
                 "proceeds are on the units held). Each case is named in "
                 "a warning."),
            Rule(R.US_CRYPTO_02,
                 "USD stablecoins (" + _stable_text() + "), on "
                 "Kraken and Coinbase alike, are property like any coin: "
                 "buying one is a purchase, selling or spending one is a "
                 "sale (a de-peg is a gain or loss), and a payment in one "
                 "is written as a sale. A swap against a stablecoin, a "
                 "reward or a fee in one is valued at its 1.00 USD par "
                 "(on Kraken ahead of any USD value the export states; a "
                 "Coinbase row keeps the value Coinbase states for it, "
                 "par when it states none); a sale for dollars at the fill's price, a Coinbase "
                 "Convert into dollars at the amount in its Notes."),
            Rule(R.US_CRYPTO_03,
                 "A Kraken fee paid in a coin is a sale of that coin: on a move of coins (a "
                 "withdrawal, a deposit, a transfer to another Kraken user or a Hybrid Earn "
                 "withdrawal), on a fiat deposit or withdrawal, on a 1:1 swap between two codes "
                 "of one coin, or a staking fee paid in another coin. A negative fee (coins given "
                 "back) is refused, naming the row. A commission withheld in the reward asset is "
                 "already netted by the import convention, not another sale (US-INC-STAKING)."),
            Rule(R.US_CRYPTO_04,
                 "A trade fee taken in a coin reduces the coins bought or "
                 "adds to the coins sold.", cont=True),
            Rule(R.US_CRYPTO_05,
                 "A send that arrives on another of your exchanges (or the "
                 "same exchange in another crypto account) from 10 minutes "
                 "before it to 3 days after it, with 90% to 100% of the "
                 "coins sent — also as two deposits, or two sends landing "
                 "as one deposit — is treated as your own move; sends and "
                 "arrivals are paired to pair the most sends, then lose the "
                 "fewest coins, then the closest in time." + _CRYPTO_MATCH_LIMIT + " A Kraken "
                 "Hybrid Earn withdrawal is never paired. Basis stays per "
                 "account; a move paired between two of your taxable "
                 "crypto accounts carries the coins that arrived — the "
                 "sending account's lots, first in first out, with their "
                 "basis and purchase dates — to the receiving account "
                 "(US-BASIS-05; the run then blends those crypto accounts, "
                 "with no wash-sale rule). When fewer coins arrive and the "
                 "sending "
                 "exchange states no fee (a Coinbase Send hides the "
                 "network fee in the quantity), the coins that did not "
                 "arrive paid the network fee: a sale of them at fair "
                 "value (a stablecoin's at its 1.00 USD par), written to "
                 "crypto_sends.tt, as a Kraken withdrawal fee is "
                 "(US-CRYPTO-03). From 2025, distinct custodians need separate "
                 "configured taxable crypto accounts. Coinbase and Kraken exports "
                 "in one account stop calculation even when a transfer pairs, "
                 "because pooling could use another custodian's lot. Keep each "
                 "custodian's exports in its own account and include both transfer "
                 "legs. Multiple files from one custodian, including Kraken Hybrid "
                 "Earn, remain supported. This check does not infer wallet identity "
                 "when the exports do not establish it."),
        ]),
        ("Crypto sends", [
            Rule(R.US_SEND_01,
                 "Paying with crypto is a sale at fair value; `tjs "
                 "crypto-sends` records it (`payment`) and writes the sale "
                 "to crypto_sends.tt. When sends.json cannot be read, a "
                 "crypto_sends.tt written from earlier decisions is not "
                 "booked: `tjs run` stops until it is fixed."),
            Rule(R.US_SEND_02,
                 "A gift is not a sale for the donor, but taxjson cannot book a US gift "
                 "yet, so gift is refused in a US project. self means continued ownership,"
                 " not a gift. From 2025, an external self transfer must identify "
                 "receiving custody through a matching transfer-in record in a separate "
                 "crypto account; a saved unmatched self decision stops crypto-sends "
                 "--write and tjs run because leaving those lots in the sending exchange "
                 "could give a later sale the wrong basis. This also applies to older "
                 "unmatched withdrawals included in a project for 2025 or later. Paired "
                 "own-account transfers carry basis and acquisition dates (US-CRYPTO-05); "
                 "a matched send does not make distinct custodians one account. "
                 "Same-custodian Kraken Hybrid Earn remains an internal move. Before 2025,"
                 " an unmatched self retains the existing inventory convention. A saved US"
                 " gift is never written as a sale.",
                 cont=True),
        ]),
        ("Options", [
            Rule(R.US_OPT_01,
                 "Premiums are taxed when the position closes (§1234)."),
            Rule(R.US_OPT_07,
                 "There is no grant timing and so no transition: a "
                 "contract written in an earlier year and closed in this "
                 "one is taxed at the close like any other, and no "
                 "project asks whether an earlier return reported its "
                 "premium.", cont=True),
            Rule(R.US_OPT_02,
                 "Exercise or assignment folds the premium into the "
                 "stock's basis or proceeds.", cont=True),
            Rule(R.US_OPT_05,
                 "Each assignment's premium goes to its own stock leg: the "
                 "same account and underlying, the delivered quantity "
                 "(contracts x the contract size — a ticker.map MULT line, "
                 "else the size the export states (IB) or a mini's 10 its "
                 "own amount shows, else 100 ASSUMED and noted once per "
                 "option root; one per futures option), priced at the "
                 "strike (read against the price in the books' currency), "
                 "dated up to 3 days before or 7 days after the "
                 "option row. Several assignments at one moment are told "
                 "apart by strike, never by row order; one delivery of "
                 "several assignments' shares (marked, or at their strike) "
                 "is the leg of each, up to its quantity, and each premium "
                 "goes to the shares its own assignment delivered of it.", cont=True),
            Rule(R.US_OPT_03, "Cash-settled options realize on the option.",
                 cont=True),
            Rule(R.US_OPT_06,
                 "Exercising a warrant or right is not a sale: its basis "
                 "and the exercise price paid become the shares' basis, "
                 "and the shares' holding period starts at the exercise. "
                 "The parser names the shares on the warrant leg (IB `Ex` "
                 "legs, RBC `Exercise` rows, paired by date); IB leaves a "
                 "leg it cannot pair a disposal at 0 with an ATTENTION "
                 "line, RBC refuses the file.", cont=True),
            Rule(R.US_OPT_04,
                 "Not modelled: §1233 and §1259. A "
                 "broad-based index option or an option on a future is "
                 "a §1256 contract: kept off Form 8949 and listed for "
                 "Form 6781, and its P/L split 60/40, as futures are "
                 "(US-FUT-02, US-FUT-03). The index option roots: "
                 + ", ".join(sorted(_index_option_roots())) + " (market "
                 "data shipped in taxjson/data/markets.toml, extended or "
                 "overridden by ticker.map `INDEXOPT ROOT [NO]` lines; "
                 "the run notes once per root when the built-in list "
                 "decided). An index option whose root is not listed is "
                 "filed as an ordinary option."),
        ]),
        ("Futures", [
            Rule(R.US_FUT_01,
                 "A futures contract is booked on its settled P/L: nothing "
                 "is paid to open one, so its notional is never converted "
                 "or reported. A close's P/L (commissions included; a "
                 "negative price keeps its sign) is "
                 "taken first in, first out from the open contracts of "
                 "its own account, and "
                 "a non-USD contract's P/L is converted at the closing "
                 "leg's rate. A fill at a negative price keeps its signed "
                 "money (a buy then receives cash: a negative cost)."),
            Rule(R.US_FUT_02,
                 "Not modelled: §1256 year-end marking to market (a "
                 "contract still open on Dec 31 is not marked) and the "
                 "§1212(c) election to carry a net §1256 loss back three "
                 "years: both by hand on Form 6781. `form-export` (8949 "
                 "and TXF) and `sum` leave every §1256 contract out of "
                 "the Form 8949 rows and totals and list it, with its "
                 "P/L, for Form 6781. Every futures contract is taken "
                 "as a §1256 contract except one whose root a ticker.map "
                 "`SECFUT ROOT` line declares a security future (a "
                 "single-stock or narrow-based index future, IRC "
                 "§1256(b)(2)(A), held by anyone but a dealer): its P/L "
                 "is a capital gain or loss of its own holding period on "
                 "Form 8949 (a gain as proceeds, a loss as cost), and a "
                 "loss on it can be a wash sale."
                 " An option on that declared security future is also excluded from "
                 "section 1256 for a nondealer: its actual option cost and sale proceeds "
                 "go on Form 8949, and its loss is subject to the wash-sale rule.",
                 cont=True),
            Rule(R.US_FUT_03,
                 "The year's net gain or loss of §1256 contracts (Form "
                 f"6781 line 7) is "
                 f"{_pct(1 - _te().US_1256_LONG_TERM_SHARE)} short-term "
                 f"and {_pct(_te().US_1256_LONG_TERM_SHARE)} long-term, "
                 "whatever each contract's holding period (IRC "
                 "§1256(a)(3); Form 6781 lines 8 and 9, to Schedule D "
                 "lines 4 and 11): the estimate, `carryover` and "
                 "close-year's carry-forward record net each part with "
                 "the gains of its term, and the record keeps the parts "
                 "(`section_1256_short_term`, `section_1256_long_term`). "
                 "A record closed before taxjson split it, which carried "
                 "a loss out, carried the §1256 P/L in it as short-term: "
                 "`carryover` and the estimate say so, and closing that "
                 "year again with --force splits it."),
        ]),
        ("Reports", [
            Rule(R.US_RPT_01,
                 "`tjs form-export --form 8949`: Form 8949 rows (Part "
                 "I short-term, Part II long-term;"),
            Rule(R.US_RPT_02, "wash sales as code W).", cont=True),
            Rule(R.US_RPT_11,
                 "From tax year 2025 a crypto account's dispositions are "
                 "digital assets: their own Form 8949 group on boxes "
                 "G/H/I (short-term) or J/K/L (long-term), with their own "
                 "totals in the export, `sum` and the close-year lock; "
                 "securities stay on A/B/C and D/E/F. Earlier years put "
                 "them with the securities.", cont=True),
            Rule(R.US_RPT_03,
                 "`--form txf` writes a TurboTax TXF file of the "
                 "securities rows (boxes A-F); boxes G-L have no TXF "
                 "code, so their rows are left out with a warning.",
                 cont=True),
            Rule(R.US_RPT_09,
                 "Form 8949 cells are rounded half-up to the cent and (h) "
                 "= (d) - (e) + (g) on the rounded cells, so a half-cent "
                 "wash-sale adjustment shows as the allowed gain the other "
                 "reports print."),
            Rule(R.US_RPT_12,
                 "`tjs stats` (and `tjs win-rates`, the same "
                 "trades per ticker, account or month) is a view, not a "
                 "filing number: its "
                 "win/lose statistics count each closed trade's economic "
                 "P/L before any wash-sale denial (the denied total on its "
                 "own line). A closed trade is one closing disposition: "
                 "a sale that takes several FIFO lots is one trade, its "
                 "lots' P/L added. A disallowed loss counts once, in the loss "
                 "sale's P/L, and the replacement's sale counts without "
                 "the §1091(d) basis add (a short: without the cut to its "
                 "proceeds). It covers the taxable accounts unless a "
                 "retirement "
                 "account (IRA) is named. A written option is one trade "
                 "from write to close; an assigned one keeps its premium "
                 "as the option's P/L, which the view takes back out of "
                 "the shares' amount realized or basis it was folded "
                 "into. A distribution beyond a lot's basis (the "
                 "§301(c)(3) gain, not a trade) takes the premium and "
                 "the §1091(d) add the basis held first: a later sale "
                 "no longer carries them. A sale with any lot of "
                 "unknown cost is left out whole, counted apart."),
            Rule(R.US_RPT_04,
                 "`tjs estimate`: federal tax only (single filer, "
                 "standard deduction, NIIT), for planning."),
            Rule(R.US_RPT_07,
                 "It treats every dividend as qualified, payments in lieu "
                 "and staking as ordinary income, gains with no term as "
                 "short-term, §1256 P/L "
                 f"{_pct(1 - _te().US_1256_LONG_TERM_SHARE)} short-term "
                 f"and {_pct(_te().US_1256_LONG_TERM_SHARE)} long-term "
                 "(US-FUT-03; it names the amount), and a net "
                 "capital loss as "
                 "offsetting up to "
                 f"{_usd(_te().US_ORDINARY_LOSS_CAP)} of ordinary income; foreign tax credits, "
                 "interest and state tax are left out.", cont=True),
            Rule(R.US_EST_CARRY_TERM,
                 "A capital loss carryover keeps its term: --other-losses "
                 "is the short-term carryover (Schedule D line 6) and "
                 "--long-term-losses the long-term one (line 14); each "
                 "offsets gains of its own term first, the rest the other "
                 "term's (line 16).", cont=True),
            Rule(R.US_EST_CEILING,
                 "Long-term gains and qualified dividends are taxed at "
                 "the capital-gain rates stacked on the ordinary income, "
                 "and the tax is at most the tax on all of the taxable "
                 "income at the ordinary rates (Pub 505 Worksheet 2-7 "
                 "lines 39-40, the Qualified Dividends and Capital Gain "
                 "Tax Worksheet).", cont=True),
            Rule(R.US_EST_NIIT_LOSS,
                 f"That up-to-{_usd(_te().US_ORDINARY_LOSS_CAP)} capital "
                 "loss deduction also reduces "
                 "net investment income for NIIT (Form 8960 line 5a).",
                 cont=True),
            Rule(R.US_EST_CARRY_TI,
                 "The carryforward it shows counts as used only the part "
                 f"of the {_usd(_te().US_ORDINARY_LOSS_CAP)} that taxable "
                 "income absorbs (Capital Loss "
                 "Carryover Worksheet line 4); when [carryover] claimed "
                 "has the year's entry, that deduction (the filed "
                 "return's), as far as the year's net loss allows.",
                 cont=True),
            Rule(R.US_EST_VINTAGE,
                 "Brackets, the standard deduction and the capital-gain "
                 "brackets are the tax year's own table; a year with none "
                 "uses the newest earlier table and a year before the "
                 "earliest uses the earliest (the printed vintage and a "
                 "note say so).", cont=True),
            *_us_estimate_tables(),
            Rule(R.US_RPT_08,
                 "`tjs carryover`: the short- and long-term capital "
                 "loss carryover (Schedule D worksheet), assuming the "
                 f"{_usd(_te().US_ORDINARY_LOSS_CAP)} ordinary offset is "
                 "used each year unless "
                 "taxjson.toml's [carryover] claimed records otherwise. A "
                 "year before the "
                 "project year that has a close-year lock (filed/<year>.json "
                 "or prior_year_record) takes the lock's filed Form 8949 "
                 "Part I / Part II gains instead of the rebuilt ones; a "
                 "year after the project year is partial and the carryover "
                 "stops at the project year. Each year's net is the "
                 "run's, unless supplied by a filed lock: a wash-sale "
                 "basis add stays in the replacement sale's legal year "
                 "and differences from filed figures require review "
                 "(US-WASH-22). It creates no loss in a later year, "
                 "and a sale with an unknown cost (no purchase in the "
                 "books, in a crypto account too) is in no year's net: "
                 "it is named and its year marked incomplete."),
            Rule(R.US_CARRY_01,
                 "`tjs close-year` records in filed/<year>.json the "
                 "short- and long-term capital loss carryover carried in "
                 "and carried out, from the same estimate (the "
                 f"{_usd(_te().US_ORDINARY_LOSS_CAP)} "
                 "deduction counted as used only as far as taxable income "
                 "absorbs it, or as the year's [carryover] claimed entry "
                 "says, short-term first), and the deduction it counted; "
                 "with neither the entry nor [estimate] other_income it "
                 "says how much of the deduction that left unused."),
            Rule(R.US_CARRY_02,
                 "The estimate's carryovers are --other-losses / "
                 "--long-term-losses (or their [estimate] keys); when "
                 "neither is given, the short- and long-term carryover "
                 "the latest close-year lock before the project year "
                 "carried out — it prints where they came from.",
                 cont=True, keys=("prior_year_record",)),
            Rule(R.US_CARRY_03,
                 "`tjs handoff` flags [estimate] other_losses / "
                 "long_term_losses that differ from what the closed year "
                 "carried out, and a [carryover] claimed entry for the "
                 "closed year that differs from the deduction its record "
                 "counted as used (a record that names none: what its "
                 "balance implies).", cont=True),
            Rule(R.US_CARRY_04,
                 "`tjs carryover` takes the short- and long-term "
                 "carryover a close-year lock recorded as the running "
                 "carryover at that year end, and that year's 3K OFFSET "
                 "is the deduction the lock counted as used.", cont=True),
            Rule(R.US_AMT_01,
                 "The alternative minimum tax (Form 6251) and its credit "
                 "(Form 8801) are not modelled: there is no `amt` "
                 "command and no minimum tax carryover in a US project.",
                 cont=True),
            Rule(R.US_RPT_05,
                 "`tjs edge-cases`: every trade whose tax year or "
                 "wash-sale verdict turns on a boundary, the window on "
                 "trade dates whatever tax_date says; with no still-held "
                 "test, a sale near day 30 decides nothing, a long call "
                 "is listed as a warning only, a stock dividend is not a "
                 "purchase (never an in-window acquisition), and crypto "
                 "has no window."),
            Rule(R.US_RPT_13,
                 "Its disallowed losses carried into the next year are "
                 "the ones still in the basis of the lots held at the "
                 "end of Dec 31 of the project year, as the engine's "
                 "walk on trade dates leaves them (a tax_date = "
                 "\"settle\" project reads the day on settlement dates: "
                 "a sale traded Dec 31 that settles in January is a "
                 "next-year disposition, its lots still held, and a "
                 "purchase settling in January is not yet held): a "
                 "later trade changes nothing; the walk is "
                 "not cut at Dec 31, so a January purchase still "
                 "disallows a December loss, and that lot, which takes "
                 "the basis add, is not a Dec 31 lot; a basis add to "
                 "shares sold before the loss (US-WASH-22) is in that "
                 "sale, never in a held lot." + _YE_CROSSING, cont=True,
                 keys=("tax_date",)),
            Rule(R.US_RPT_10,
                 "`tjs checklist`'s slip step names Form 1099-B for "
                 "securities and, from tax year 2025, Form 1099-DA for a "
                 "broker's digital-asset (crypto) sales (gross proceeds "
                 "only for 2025; basis for covered assets from 2026)."),
            Rule(R.US_RPT_06,
                 "`tjs close-year` records each closed year's sales, "
                 "year-end positions and basis (a disallowed loss "
                 "included in the replacement's basis, as `list` shows; "
                 "none in an account marked crypto, US-WASH-13), each "
                 "lot held at Dec 31 (its account, acquisition and "
                 "holding-period dates, units and basis, in FIFO "
                 "order), its country and date basis; `handoff` flags "
                 "an opening whose lots differ from the record's even "
                 "where each security's units and total basis match (a "
                 "FIFO sale takes a lot's basis and term), and also "
                 "income the two projects date on different sides of "
                 "Dec 31 (a RIC January dividend kept in one and not the "
                 "other); `check-filed` and `handoff` refuse a record "
                 "closed under Canadian rules instead of recomputing it "
                 "under US law, and the next year's `carryover` and "
                 "estimate refuse it instead of reading its "
                 "carry-forwards."),
        ]),
        ("Planning tools (wash radar, sell-check, buy-check, rebuy, "
         "safe-to-sell, harvest, watch, div-estimate)", [
            Rule(R.US_PLAN_01,
                 "Each recent loss's verdict is the US engine's own, as "
                 "of the date: the window on trade dates, purchases in "
                 "every account, IRAs included, and no still-held test — "
                 "a washed loss shows as WASHED, and no later sale "
                 "undoes it (the disallowed loss is in the replacement's "
                 "basis, or lost for good when the replacement is in an "
                 "IRA, US-WASH-11). The date a held position clears "
                 "(LOCKED, EXITABLE, CAUTION) is the first trading day "
                 "from the 31st day after the buy's trade date."),
            Rule(R.US_PLAN_02,
                 "A long call bought in the window is a note only, for an "
                 "existing loss and for a loss sale today, as are a "
                 "warrant, an adjusted-series call and a futures option; "
                 "an IRA purchase the engine already matched to an "
                 "earlier loss is not counted again (share for share), "
                 "and a short position's trigger is a new short sale: "
                 "after a short-cover loss a buy is never a replacement "
                 "(buy-check says so), only a re-short before the window "
                 "closes is — beside a long loss in the window, the "
                 "buy's wait and amount are the long loss's alone, a "
                 "share bought now replacing a share of the earliest "
                 "open loss first. A §1256 contract (a futures contract, "
                 "an option on one, a broad-based index option) gets no "
                 "re-entry date (outside §1091, US-WASH-18), and the "
                 "notes are repeated by sell-check and harvest whatever "
                 "the row's verdict.",
                 cont=True),
            Rule(R.US_PLAN_04,
                 "Their verdicts cover the project's own accounts only and "
                 "say so: a purchase by your spouse or by a corporation "
                 "you control also makes a loss a wash sale (IRS Pub. "
                 "550), and those accounts are not in the project."),
            Rule(R.US_PLAN_05,
                 "harvest counts a loss in an account marked crypto as "
                 "claimable now, with no wash-sale advice: those "
                 "accounts are outside the wash-sale rule (US-WASH-13); "
                 "buy-check and sell-check answer a coin held there "
                 "(a bare symbol, ETH) the same way, and an equity "
                 "sharing its root (SAMPLT.US) keeps its own verdict under "
                 "its own name."),
            Rule(R.US_PLAN_06,
                 "`rebuy` lists every loss sale whose window is still "
                 "open with its re-entry date, the radar's own: the "
                 "first trading day from the 31st day after the latest "
                 "loss sale's trade date that a buy "
                 "can still disallow (not a loss the engine already "
                 "disallowed in full, nor a short-cover loss, which only "
                 "a new short sale replaces), the same date wash-radar "
                 "and buy-check give. A buy in any of your accounts "
                 "counts, an IRA included, where the disallowed loss is "
                 "lost for good; another listing of the same security "
                 "counts too, and an option series has its own date."),
            Rule(R.US_PLAN_07,
                 "`div-estimate` projects each held position's dividends "
                 "from its own history in the books (frequency, the "
                 "latest per-share amount on that schedule, shares held "
                 "now; a payment off the schedule, a special, is named and left out; a history too short to settle a schedule, one to three payments on a quarterly grid, is projected "
                 "quarterly, shown as assumed, until a quarterly date passes with the shares held and no payment) and dates each "
                 "projected payment by its pay date (a listed RIC's "
                 "January dividend: the year before): planning numbers, "
                 "never a filed figure."),
            Rule(R.US_PLAN_08,
                 "`option-yield` sums an underlying's option trades over "
                 "a window as money: premiums received and paid, the "
                 "profit or loss of the contracts closed in it (matched "
                 "per account and series, first in first out) and that "
                 "profit over the cost of the underlying's shares held "
                 "now in the options' currency (over the strike notional "
                 "open in the window where none are held; none where "
                 "their cost is in another currency, never converted), "
                 "annualized. Planning numbers, never a "
                 "filed figure: the §1234 treatment of each premium is in the "
                 "gains."),
            Rule(R.US_PLAN_09,
                 "`plot-tax` charts the tax the year's investment income "
                 "generated month by month: the estimator `estimate` "
                 "uses, run on the taxable accounts' gains and income "
                 "dated up to each month's end on the same inputs (other "
                 "income, carry-forwards), a month's tax being that run "
                 "less the month before's; the running total through "
                 "December is the year's estimate. Planning numbers, "
                 "never a filed figure."),
        ]),
        ("Project country", _ownership(c)),
    ]


def rule_sections(country: str, settings: Dict[str, Any]
                  ) -> List[RuleSection]:
    """[(title, [Rule])] for `country` with `settings` in force. An
    unknown country raises lib/country.CountryError."""
    c = _C.canonical_country(country)
    settings = as_settings(settings)
    return _usa(settings) if c == _C.USA else _canada(settings)


def _bullets(rules: List[Rule], ids: bool = False) -> List[str]:
    out: List[str] = []
    last_id = None
    for r in rules:
        # A claim split around another (US-WASH-01's sentence) shows its
        # id once per bullet.
        tag = f"[{r.id}] " if ids and r.id != last_id else ""
        text = tag + r.text
        if r.cont and out:
            out[-1] = f"{out[-1]} {text}"
        else:
            out.append(text)
        last_id = r.id
    return out


def sections(country: str, settings: Dict[str, Any],
             ids: bool = False) -> List[Section]:
    """[(title, [bullet])]: the rendered statements."""
    return [(t, _bullets(rs, ids)) for t, rs in
            rule_sections(country, settings)]


# A full stop after these is not a sentence's end: "e.g. ZZZ.TO",
# "Treas. Reg. §1.1091-1", "Rev. Rul. 2023-14", "IRS Pub. 550", "s. 47".
_ABBREVIATIONS = frozenset(("e.g", "i.e", "etc", "vs", "cf", "No", "Reg",
                            "Rev", "Rul", "Pub", "Treas", "s", "ss"))
_YEAR_TABLE = re.compile(r": (?=\d{4}: )")


def _sentences(text: str) -> List[str]:
    """`text` cut into its sentences: at a full stop, `?` or `!` that a
    space and a capital, a digit, a backtick, a quote or a `[rule id]`
    follow, never inside brackets or backticks, after an abbreviation or
    in an ellipsis. A first sentence that opens a table of years ("...:
    2024: ...") ends at its colon, each year its own sentence."""
    out: List[str] = []
    start = depth = 0
    tick = False
    for i, ch in enumerate(text):
        if ch == "`":
            tick = not tick
        elif tick:
            continue
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif (ch in ".?!" and depth == 0 and text[i + 1:i + 2] == " "
              and (text[i + 2:i + 3].isupper() or text[i + 2:i + 3].isdigit()
                   or text[i + 2:i + 3] in ("`", '"', "["))
              and text[i - 1:i] != "."):
            word = re.search(r"[A-Za-z.]*$", text[start:i]).group(0)
            if word.split(".")[-1] not in _ABBREVIATIONS \
                    and word not in _ABBREVIATIONS:
                out.append(text[start:i + 1])
                start = i + 2
    out.append(text[start:])
    if out:
        lead = _YEAR_TABLE.split(out[0], maxsplit=1)
        if len(lead) == 2:
            out[:1] = [lead[0] + ":", lead[1]]
    return [s.strip() for s in out if s.strip()]


# A sentence longer than this (three lines or more at the house width)
# is cut at its top-level semicolons too: its clauses are the items.
_LONG_SENTENCE = 230


def _clauses(sentence: str) -> List[str]:
    """`sentence` cut after each `; ` outside brackets and backticks
    when it is longer than _LONG_SENTENCE; else the sentence."""
    if len(sentence) <= _LONG_SENTENCE:
        return [sentence]
    out: List[str] = []
    start = depth = 0
    tick = False
    for i, ch in enumerate(sentence):
        if ch == "`":
            tick = not tick
        elif tick:
            continue
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == ";" and depth == 0 and sentence[i + 1:i + 2] == " ":
            out.append(sentence[start:i + 1])
            start = i + 2
    out.append(sentence[start:])
    return [s.strip() for s in out if s.strip()]


def render(country: str, settings: Dict[str, Any],
           width: Optional[int] = None, ids: bool = False) -> str:
    """The plain text: a title, then each section's statements as `- `
    items wrapped at `width` (default: the house width, lib/out; 0 = one
    line per sentence). A statement of several sentences is its first
    sentence, the others `- ` items under it (`_sentences`); `--json`
    keeps each statement whole. Words and rule ids are never broken. No
    settings (outside a project, `--country`): the title says "default
    settings" — there is no project (backlog TJ-0187)."""
    settings = as_settings(settings)
    from taxjson.lib.out import Doc
    c = _C.canonical_country(country)
    name = ("United States (experimental)" if c == _C.USA
            else _C.DISPLAY_NAME[c])
    year = settings.year
    d = Doc(f"TAX LOGIC — {name}" + (f", tax year {year}" if year else "")
            + (", default settings" if settings.empty
               else ", with this project's settings"), width_=width)
    for title, rules in sections(c, settings, ids=ids):
        d.section(title.upper())
        for statement in rules:
            lead, *more = [c for s in _sentences(statement)
                           for c in _clauses(s)]
            d.item(lead, indent="  ")
            d.items(more, indent="    ")
    d.blank()
    d.para("Detail and sources: docs/tax-rules.md and REFERENCES.md. taxjson "
           "computes; it does not give tax advice.")
    return d.text()


def variants(country: str):
    """Every settings combination of VARIANT_AXES for `country`."""
    c = _C.canonical_country(country)
    axes = VARIANT_AXES[c]
    year = 2026
    for combo in itertools.product(*axes.values()):
        st = {k: (year if v == YEAR else v)
              for k, v in zip(axes, combo) if v is not None}
        st["country"] = c
        st["year"] = year
        yield st


def catalog(country: Optional[str] = None) -> Dict[str, Rule]:
    """{id: Rule} over every settings variant (the first rendering of
    each id, `keys` merged across its renderings). The full set of ids
    tests may name."""
    out: Dict[str, Rule] = {}
    for c in ([_C.canonical_country(country)] if country
              else list(_C.COUNTRIES)):
        for st in variants(c):
            for _t, rules in rule_sections(c, st):
                for r in rules:
                    prev = out.get(r.id)
                    if prev is None:
                        out[r.id] = r
                    elif not set(r.keys) <= set(prev.keys):
                        out[r.id] = Rule(prev.id, prev.text,
                                         tuple(sorted(set(prev.keys)
                                                      | set(r.keys))),
                                         prev.cont)
    return out


def rule_country(rule_id: str) -> str:
    """The country a rule id belongs to, from its prefix."""
    if rule_id.startswith("CA-"):
        return _C.CANADA
    if rule_id.startswith("US-"):
        return _C.USA
    raise ValueError(f"rule id {rule_id!r} has no CA-/US- prefix")


# ---------------------------------------------------------------------
# Law constants, rendered from the constants the code computes with
# (lib/tax_estimate, lib/instalment_rates, lib/corp_actions): one
# source, so the statement cannot drift from the number used. Each
# country's tables are rendered only in that country's section.

_PROVINCE_NAMES = {"ON": "Ontario", "BC": "British Columbia",
                   "AB": "Alberta"}


def _te():
    from taxjson.lib import tax_estimate
    return tax_estimate


def _corp():
    from taxjson.lib import corp_actions
    return corp_actions


def _inst():
    from taxjson.lib import instalment_rates
    return instalment_rates


def _pct(rate: float) -> str:
    from taxjson.lib.tax_estimate import fmt_pct
    return fmt_pct(rate)


def _usd(amount: float) -> str:
    from taxjson.lib.tax_estimate import fmt_dollars
    return fmt_dollars(amount)


def _bands(brackets) -> str:
    """'15% to $55,867, 20.5% to $111,733, 33% above'."""
    out = []
    for upper, rate in brackets:
        out.append(f"{_pct(rate)} above" if upper == float("inf")
                   else f"{_pct(rate)} to {_usd(upper)}")
    return ", ".join(out)


def _vintages() -> List[Tuple[str, Dict[str, Any]]]:
    from taxjson.lib.tax_estimate import _VINTAGES
    return sorted(_VINTAGES.items(), key=lambda kv: int(kv[0]))


def _ca_fed_table() -> str:
    parts = [f"{y}: {_bands(t['CA_FED_BRACKETS'])}; basic personal "
             f"amount {_usd(t['CA_FED_BPA'])} down to "
             f"{_usd(t['CA_FED_BPA_MIN'])}"
             for y, t in _vintages()]
    return ("Federal tax by year (taxable income bands; the basic "
            "personal amount, enhanced down to minimum): "
            + ". ".join(parts) + ".")


def _ca_prov_table(code: str) -> str:
    parts = []
    for y, t in _vintages():
        p = t["CA_PROVINCES"].get(code)
        if p is None:
            continue
        bits = [_bands(p["brackets"]), f"basic personal amount "
                f"{_usd(p['bpa'])}"]
        if p.get("surtax"):
            bits.append("surtax " + " plus ".join(
                f"{_pct(r)} of basic provincial tax over {_usd(thr)}"
                for thr, r in p["surtax"]))
        bits.append(f"minimum tax factor {_pct(p['amt_factor'])}"
                    + (" (assumed until the year's form is published)"
                       if p.get("amt_factor_assumed") else ""))
        parts.append(f"{y}: " + "; ".join(bits))
    return (f"{_PROVINCE_NAMES.get(code, code)} by year: "
            + ". ".join(parts) + ".")


def _ca_provinces() -> List[str]:
    seen: List[str] = []
    for _y, t in _vintages():
        for code in t["CA_PROVINCES"]:
            if code not in seen:
                seen.append(code)
    return seen


def _ca_dtc_text() -> str:
    from taxjson.lib.tax_estimate import (CA_ELIGIBLE_GROSSUP,
                                          CA_FED_DTC_ELIGIBLE)
    prov = []
    for code in _ca_provinces():
        rates = {y: t["CA_PROVINCES"][code]["dtc_eligible"]
                 for y, t in _vintages() if code in t["CA_PROVINCES"]}
        if len(set(rates.values())) == 1:
            prov.append(f"{code} {_pct(next(iter(rates.values())))}")
        else:
            prov.append(f"{code} " + ", ".join(
                f"{_pct(r)} in {y}" for y, r in rates.items()))
    return (f"Eligible dividends are grossed up "
            f"{_pct(CA_ELIGIBLE_GROSSUP - 1)} (x{CA_ELIGIBLE_GROSSUP:g}); "
            f"the dividend tax credit is a share of the grossed-up "
            f"amount: federal {_pct(CA_FED_DTC_ELIGIBLE)}, "
            + ", ".join(prov) + ".")


def _on_health_premium_text() -> str:
    from taxjson.lib.tax_estimate import ON_HEALTH_PREMIUM
    parts = [f"over {_usd(floor)}: {_usd(at)} plus {_pct(rate)} of the "
             f"excess, at most {_usd(cap)}"
             for floor, at, rate, cap in ON_HEALTH_PREMIUM]
    return (f"The Ontario Health Premium on taxable income (not indexed): "
            f"nil to {_usd(ON_HEALTH_PREMIUM[0][0])}; "
            + "; ".join(parts) + ".")


def _ca_prescribed_rates_text() -> str:
    from taxjson.lib.instalment_rates import PUBLISHED_FROM, PUBLISHED_RATES, PUBLISHED_THROUGH
    segs: List[str] = []
    last = None
    for eff, r in PUBLISHED_RATES:
        if r != last:
            segs.append(f"{_pct(r)} from {eff}")
            last = r
    return (f"Without [instalments] prescribed_rate(s), the interest rate "
            f"is CRA's published rate on overdue taxes by quarter: "
            + ", ".join(segs) + f". Days after {PUBLISHED_THROUGH} assume "
            f"the last rate ({_pct(PUBLISHED_RATES[-1][1])}) and days "
            f"before {PUBLISHED_FROM} the first; the report says when it "
            f"assumed one.")


def _ca_balance_due_text() -> str:
    from taxjson.lib.instalment_rates import balance_due_label
    return (f"Instalment interest runs to the balance-due day, "
            f"{balance_due_label()} of the next year (or today, if "
            f"earlier); a payment dated after it is not an instalment of "
            f"the year, unless it falls on a weekend: a payment on the "
            f"next business day is on time and belongs to the year (it "
            f"earns no credit interest).")


def _ca_estimate_tables() -> List[Rule]:
    """The Canadian estimate's per-year tables (after CA-EST-VINTAGE)."""
    out = [Rule(R.CA_EST_FED_TABLE, _ca_fed_table()),
           Rule(R.CA_EST_DTC, _ca_dtc_text())]
    for code in _ca_provinces():
        out.append(Rule(R.CA_EST_PROVINCE_TABLES[code], _ca_prov_table(code)))
    out.append(Rule(R.CA_EST_OHP, _on_health_premium_text()))
    return out


def _ca_instalment_tables() -> List[Rule]:
    return [Rule(R.CA_INST_RATES, _ca_prescribed_rates_text(), cont=True),
            Rule(R.CA_INST_DUE, _ca_balance_due_text(), cont=True)]


def _us_estimate_tables() -> List[Rule]:
    """The US estimate's per-year tables and NIIT (after
    US-EST-VINTAGE)."""
    from taxjson.lib.tax_estimate import (US_NIIT_MAGI_THRESHOLD,
                                          US_NIIT_RATE)
    parts = [f"{y}: standard deduction {_usd(t['US_STD_DEDUCTION'])}; "
             f"ordinary income {_bands(t['US_ORD_BRACKETS'])}; long-term "
             f"gains and qualified dividends "
             f"{_bands(t['US_LTCG_BRACKETS'])}"
             for y, t in _vintages()]
    return [
        Rule(R.US_EST_TABLE,
             "Federal tax by year (single filer; taxable income bands): "
             + ". ".join(parts) + "."),
        Rule(R.US_EST_NIIT,
             f"NIIT is {_pct(US_NIIT_RATE)} of the lesser of net "
             f"investment income and modified AGI over "
             f"{_usd(US_NIIT_MAGI_THRESHOLD)} (single filer, IRC §1411).",
             cont=True),
    ]
