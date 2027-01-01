# What taxjson does not do

taxjson turns broker exports into capital-gains and income figures you can check line by line. This page
says where it stops: what it does not do at all, how far each country is supported, and the limits that
are there by design, each with what to do instead. Bugs (behaviour that is meant to work and does not)
are in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md); problems with a known fix are in
[docs/troubleshooting.md](troubleshooting.md).

## In one page

- **No tax advice.** taxjson computes and shows its work. It does not tell you how to file, and no output
  has been reviewed by a tax professional. Check it against your slips (T5008, T5, T3, 1099-B) and your
  accountant.
- **It does not prepare or file a return.** No T1 or Form 1040, no NETFILE or e-file. It gives you the
  figures for Schedule 3, Form 8949 / Schedule D (and a TurboTax TXF file), T1135 and the income lines;
  you enter them in your tax software.
- **Investment income only.** Employment, business, rental and pension income, credits and deductions
  are not computed. `tjs estimate`, `tjs amt` and `tjs instalments` are planning figures built on the
  books plus the few amounts you type in; they say so in their output.
- **Estimate scope.** Canada: federal plus Ontario, British Columbia or Alberta (other provinces, Quebec
  included, are refused). US: single filer, standard deduction, no state tax.
- **Runs locally; no web UI, no cloud.** Your files stay on your computer. `tjs run` reaches the network
  only for FX rates (Bank of Canada, Yahoo Finance), missing crypto prices and crypto-send values, and
  the closing price of an in-kind move with no value of its own (Yahoo Finance), each on a cache miss; the commands that quote today's prices (`tjs harvest`, `tjs tips --online`) ask Yahoo Finance
  too, and `tjs technicals` and `tjs stress` ask it for a year of each holding's daily closes (once a day, cached in work/; `stress`: an option's underlying's, never an option price). `TAXJSON_OFFLINE=1` forbids all of it. Broker download (`tjs fetch`) is the separate taxjson-fetch
  plugin (Questrade and IBKR Flex). SECURITY.md lists every network call.
- **Only the listed brokers.** Interactive Brokers, Questrade, RBC Direct Investing, Webull, Kraken and
  Coinbase have parsers. Any other broker's CSV is read through a column mapping you write (the generic
  importer: shares, options and futures, not crypto; an exercise or assignment through its `assign_buy` / `assign_sell` targets, a warrant's exercise by hand).
- **Your books only.** Trades of a spouse or a company you control are not read unless you add them as
  an account (see "Purchases by an affiliated person" below).
- **No specific-lot identification in the US.** The US engine sells lots first in, first out.
- **Some rules are not modelled** (US §1256 marking, 1040-ES, US AMT, non-eligible dividends in the
  estimate and others below). `tjs tax-logic` lists every rule it does apply.
- **FX on foreign cash: no promise yet.** `tjs fx-cash`'s default ledger (`fx_cash_ledger = "v1"`) shows
  no reportable figure (NOT RELIABLE); ledger v2 is opt-in and under audit. Neither is part of what
  1.0.0 promises: `tjs fx-cash`, the `fx_cash_*` keys and the `.tt` cash lines may change (see
  "Foreign cash" below).

## Status by country

- **Canada: supported.** It is used on real multi-account books (several brokers, registered and taxable
  accounts, options, crypto), and the books it builds are checked against the brokers' own positions
  exports with `tjs sanity`.
- **United States: experimental.** The rules (FIFO lots, wash sales under §1091, holding periods,
  Form 8949) are implemented and unit-tested, but have not been validated on a real account. Treat its
  output as a draft and check every figure against your 1099-B.
- **From 1.0.0.** What a release keeps is listed in [docs/upgrading.md](upgrading.md#what-100-keeps)
  ("What 1.0.0 keeps": the commands and their flags, the settings and project files, the `--json`
  shapes, the exit codes and the files read from one release to the next); one that has to change is
  listed there, with what to do. Report text may change in any release, and `work/` is internal.

## Limitations by design

Each entry says what taxjson does not do and what to do instead. These are choices, missing data in the
exports, or rules outside the scope; they are not bugs. `tjs tax-logic` states the rules that are applied.

### Broker exports

#### Webull exercise/assignment inference

Webull's Trading Summary has no exercise or assignment code: it shows a $0 option close and a separate
share trade at the strike. taxjson pairs the two (premium folded into the shares' cost or proceeds) only
when the share trade is on the same underlying, in the matching direction, for the contract's deliverable
size, at the strike, settles 1 day before to 7 days after the close, and carries the account's
exercise/assignment charge, `[accounts.<name>] exercise_fee` (for example 1.00). Without `exercise_fee`
nothing is paired; each candidate is named. A trade at the strike with an ordinary commission, or a
quantity that does not match the close one-to-one, is named as a warning, not paired. Exports beside the
file are searched (a Dec 31 assignment whose shares settle in January); exports of another Webull account
never are.
**Instead:** set `exercise_fee` to your broker's charge; book a pair it names but cannot match as `.tt`
ASSIGN lines.
**Code:** `src/taxjson/lib/brokerages/webull.py` — `_mark_assignments`, `_check_zero_closes`

#### Webull exports carry no income

The Trading Summary holds buys and sells only, so Webull dividends and interest are in no input. A DIV or
other row that does appear is a `Warning: UNBOOKED:` line (fatal under `tjs run --strict`).
**Instead:** enter the T5 amounts as `.tt` lines in the account's folder, such as
`INTEREST 2025-12-31 16:00:00 USD 12.34` (a slip with a blank box 27 is CAD) or a `DIVIDEND` line.

#### Kraken fiat conversions are not modeled

A Kraken fill whose traded coin is a fiat currency once stablecoins are folded (`USD/CAD`, `USDC/USD`,
`USDT/CAD`) and an instant trade between two fiat legs are counted as non-events
(`forex conversion … not modeled — KNOWN_ISSUES`); no fake `USD` or `CAD` position is booked. Coinbase
`Buy USDC` / `Sell USDC` rows are treated the same way, and the USDC leg of a `*-USDC` Advanced Trade is
cash. In a Canada project a USD stablecoin is US-dollar cash (a fill more than 2% off 1.00 USD prints a
de-peg warning), so the USD/CAD movement while you hold it is not booked as a gain of the coin. In a US
project every USD stablecoin is property: swaps, rewards and fees in it are sales and purchases of the
coin (tax-logic US-CRYPTO-02).
**Instead:** foreign-cash gains are `tjs fx-cash`'s job (see "Foreign cash" below); its opt-in ledger v2
reads Kraken's and Coinbase's fiat movements.
**Code:** `src/taxjson/lib/brokerages/kraken.py` — `_fill_facts`, `_build_instant_trade`, `_kr_cash_of`

#### Kraken: a wallet whose export is missing is not known to be missing

A Kraken ledger export does not list the account's wallets. A wallet with no export in the folder is known
only from a move row that names it (an Earn allocation, a staking transfer). One funded another way, by a
deposit straight into it or by rewards alone, is in no figure, and nothing says so.
**Instead:** export the whole ledger, every wallet, and check the units held with `tjs sanity` against a
holdings snapshot.
**Code:** `src/taxjson/lib/brokerages/kraken.py` — `_kr_uncovered`, `_kr_is_move`

#### IB `Trades / Forex` conversions are not in the position books

An Interactive Brokers currency conversion (asset category `Forex`, such as `USD.CAD`) is counted as a
non-event of the position books (`Trades/Forex (currency conversion, not modeled — KNOWN_ISSUES)`) and
kept for the Cash Report check only; no fake currency position is booked. The default foreign-cash
ledger does not read it, which is one reason its output says NOT RELIABLE.
**Instead:** the opt-in ledger v2 (`fx_cash_ledger = "v2"`) reads each conversion at its actual amounts,
with deposits, withdrawals and the Cash Report balances.
**Code:** `src/taxjson/lib/brokerages/ib_extractor.py` — `_book_forex`, `_ib_cash_events_of`

#### Kraken staking rewards in older exports carry no price

Kraken ledgers exported before 2026 have no price on staking rewards; newer ones carry `amountusd`, which
prices the reward. An unpriced reward is priced from Yahoo Finance's daily close by
`taxjson-fill-crypto`. A failed lookup is never silent: it is warned, listed as `UNPRICED`, a validation
error on the console and fatal under `tjs run --strict`; a failed price is not cached.
**Instead:** re-export the ledger, or re-run online.
**Code:** `src/taxjson/parsers/toolbox/staking.py` — `ledger_reward_legs`; `src/taxjson/bin/fill_crypto_prices.py`

#### RBC foreign dividends are grossed up at 15% unless ticker.map gives the rate

An RBC dividend row marked `NON-RES TAX WITHHELD` carries only the net amount, so the gross is taken as
net / 0.85 (the US treaty rate) unless a ticker.map `WITHHOLD` line gives the payer's rate on the payment's day.
At 15% assumed, `tjs run` says so for each account, and so do the filing reports that show the figure (`tjs sum`,
`tjs estimate`, `tjs divs-sum`, `tjs t1135`, `tjs slip-audit`, `tjs fx-cash`, the year's lock) and a `.tt` line's
`withholding=assumed_15%`; the planning views do not yet. One rate a line: a payer's rate per payment, or another
broker's net-only rows (Questrade), cannot be given yet.
**Instead:** `WITHHOLD SYMBOL PERCENT [since=YYYY-MM-DD]` in ticker.map, the symbol as the warning names it (15
confirms the assumed rate). Only a statement that gives each payment's gross and tax confirms a rate; in Canada `tjs
slip-audit` checks the year's totals against the slip, in the boxes the books use (in the US, compare them with Form
1099-DIV or Form 1042-S).
**Code:** `src/taxjson/lib/brokerages/rbc_direct.py` — `_build_dividend`; `src/taxjson/parsers/toolbox/withholding.py` — `restate_withholding`; `src/taxjson/lib/assumed_withholding.py` — `attention`

#### Questrade dividends with tax withheld are booked at the net amount

Questrade's export gives neither the gross nor the tax of a dividend marked NON-RES TAX WITHHELD, so it is
booked net: income understated, no foreign tax credit. In a taxable account the parse prints an ATTENTION
line listing those dividends. (Interest rows are booked as interest.) A row with that mark that takes money
out is booked as a negative dividend and named in a line of its own: the export does not say whether it is the
tax or the reversal of a net dividend. One that takes back, to the cent, a net dividend of the same export is
a reversal and is not named.
**Instead:** take the gross and the withholding from the T5 or NR4 slip. If a row that takes money out is the
tax, take it out of the export and write the `.tt` TAX line the message gives.
**Code:** `src/taxjson/lib/brokerages/questrade.py` — `TAX WITHHELD`, `_say_tax_debits`

#### Questrade rows carry `commission`, the others `fee`

Questrade transactions record their charge as `commission`; every other parser uses `fee`. Gains are not
affected (the engine works from the net amount, which includes the charge) and the fee reports add both;
only a per-row report that shows one column lists the charge under a different header.
**Code:** `src/taxjson/bin/taxjson_fees.py`; `src/taxjson/engine/ca/walk.py` — `_effective_fee_for_trace`

#### RBC identity across years

The RBC parser learns identities (a symbol's listing, an option code's contract, a temporary
reorganization code's company) from all of an account's RBC exports in the project. With only this year's
export, and earlier years entered by hand in a `.tt` file, it cannot: income on a symbol no file trades
keeps the payment currency's listing (a USD return of capital is an ATTENTION line with the `TOBASE` line
that fixes it); an unknown temporary code is assumed to be the receipt's ticker (ATTENTION, with the
`ticker.map` line); an option RBC re-describes between years keeps this year's description, so the `.tt`
must use the same symbol (a close the books cannot back is an ATTENTION naming the contract and the
`GLOBAL` line that joins them). A ticker change RBC booked without a reorganization row is an ATTENTION
line giving the `.tt` line `RENAME <date> OLD NEW` (a note once that line is declared), and
only when an export in the project holds the old symbol's rows: when the old symbol's buys come in only
through the start `.tt`, the parser says nothing, and the sign is that the new symbol goes short while the old one
stays open in `tjs shares`.
**Instead:** keep the earlier years' RBC exports in `inputs/<account>/`, or add the suggested line.
**Code:** `src/taxjson/lib/brokerages/rbc_direct.py` — `build_rbc_account_context`

#### RBC year-end book-cost rows arrive the next spring

RBC posts year-end book-cost adjustments (a notional distribution, a year-end return of capital) dated
Dec 31 but only the following spring, so an export taken before then lacks them. The parse reads each
export's "Activity Export as of" date: when every export of the year was taken before the account's
posting day (`[accounts.<name>] year_end_posting`, default `"06-30"`) and a position was held at the year
end, the `.sum` says the adjustments may be missing; an export taken before Dec 31 is an ATTENTION, and
`tjs checklist` checks the latest RBC export against Jan 31.
**Instead:** export each RBC year with an end date after the following June, and keep the overlapping
files (overlapping downloads of one account are de-duplicated row by row).
**Code:** `src/taxjson/lib/brokerages/rbc_direct.py` — `rbc_coverage_messages`

#### RBC notional distributions raise the cost only

A "NOTIONAL DISTRIBUTION ADJUSTMENT TO BOOK COST" row raises the ACB; the distribution itself is income on
the fund's T3 (usually box 21) and is not in taxjson's income totals, as the parse warns. Booking it as
income needs its character, which only the slip gives.
**Instead:** take the income from the T3 (tax-logic CA-DIST-02 / US-DIST-02).
**Code:** `src/taxjson/lib/brokerages/rbc_direct.py` — `_build_book_adjust`

#### Transfers into a taxable account

In a taxable account the broker's transfer rows stay out of the books (in the transfer sidecar). Shares
that arrive from outside your books are booked as a purchase on the arrival date at the book value the
broker states on the row (Questrade "TRANSFER BOOK VALUE", RBC "BOOK VALUE"), with an ATTENTION line every
run; without a stated value (IB's transfer value is a market value) they stay out with no cost, said as
ATTENTION. That book value is the sending broker's record and may not be your ACB or basis. A US lot
booked this way starts its holding period on the arrival date, and the arrival is never treated as a
purchase for the superficial-loss / wash-sale window. A transfer out and a transfer in of the same
security and quantity within 10 days of each other cancel as one move of your own, whatever their accounts
(so an unrelated departure and arrival in that window cancel too). A slower move of your own cancels too
when the transfer in posts 11 to 45 days after a transfer out of the same security and quantity in another
of your taxable accounts and neither has another candidate: said as Info with both dates (an unrelated
pair like that cancels as well). Such an unrelated pair, exact or slow, is undone by a `.tt` `NOTOWN` line
in the receiving account's folder (the slow pair's Info line prints it): the arrival is then booked as one
from outside your books. No line makes or forces a pairing. Legs that could pair otherwise, legs in one
account, a departure partly paired or of another quantity, a leg of an in-kind move, legs more than 45
days apart and a departure after the arrival are an arrival and a departure of their own: the arrival is
said as ATTENTION, naming a departure nothing paired up to 45 days before it, while the sending account's
books keep the departed shares (a transfer out never leaves the books), so a move of your own among them
is held twice
(`tjs sanity` shows it against each broker's holdings). A listing journal with no pair id and no
ticker.map rule cancels only two listings of one root (`QZQ.TO` / `QZQ.US`); two tickers that differ need
a `TOBASE` line. A stated book value of 0 is read as no cost, never a $0 lot. `.tt` purchases for part of
an arrival's units cover nothing: the arrival is said as ATTENTION and not booked until the rest is
declared.
**Instead:** a `.tt` purchase dated on or before the arrival, or an `OPENING … cost=unknown` line,
replaces the stated value; a `.tt` `NOTOWN` line undoes a pairing that is not one move (tax-logic
CA-ACB-TRANSFER-BV / US-BASIS-TRANSFER-BV).
**Code:** `src/taxjson/lib/transfer_in.py` — `arrivals`, `attention_lines`, `OWN_MOVE_DAYS`, `SLOW_MOVE_DAYS`, `slow_pairs`, `NotOwn`

#### Positions reports: what is read

`tjs opening` and `tjs sanity` read an IB Activity Statement's Open Positions, an RBC Holdings Export
(by column label: no real export was available to pin its layout) and a holdings TOML. IB's Open
Positions Lot rows are not read, so a US opening from an IB statement has no lot dates and is skipped.
Questrade, Webull, Coinbase and Kraken have no positions export the parsers know.
**Instead:** list the lots in a holdings TOML (`acquired = "YYYY-MM-DD"`); for Questrade, the
taxjson-fetch plugin's `tjs fetch --positions` writes one.
**Code:** `src/taxjson/lib/positions_reports.py`

#### A US §355 spin-off's cash in lieu of a fraction

Under the US `tax_free_355` election the fraction a whole-share broker (Questrade, RBC) pays in cash keeps
its basis in the parent and no sale of it is booked; an RBC cash-in-lieu row is said as UNBOOKED. (A
Canadian s.86.1 rollover sells the fraction for the cash, tax-logic CA-CORP-05.)
**Instead:** book the fraction's sale in a `.tt` file.
**Code:** `src/taxjson/lib/corp_actions.py` — `_us_spinoff_tax_free_355`, `warn_unsold_spinoff_cil`

#### Export rows modelled without a real sample

A few row shapes were written from the broker's documentation or a made-up row, because no real export
holding them was available: IB's cash-in-lieu row (a Corporate Actions row containing `cash in lieu` with
a negative quantity: booked as a sale of the fraction for its Proceeds and folded into the nearest split
within a week, in this or another statement of the account), IB's `Stock Dividend` row, a Questrade
reversal (a CIL, REI or stock dividend cancelled later, in the same or another export), a Questrade
trade priced in Canadian dollars and settled in US dollars, and an RBC spin-off's cash-in-lieu
row that states its fraction (`CASH IN LIEU OF 0.5 SHS`, or the fraction in Quantity). If a broker words the row
differently, an IB row falls into the unhandled corporate actions (warned at the end of the parse) and an
unpaired Questrade reversal stops the parse; nothing is booked silently.
**Instead:** book the event in a `.tt` file, and send a redacted sample with a bug report so the shape can
be pinned.
**Code:** `src/taxjson/lib/brokerages/ib_extractor.py` — `_IB_CIL_RE`; `src/taxjson/lib/brokerages/questrade.py` — `_pair_reversals`

#### Trade reversals across export files

An IB cancellation (`Ca`) pairs with its original in the same statement or in another statement of the
same account; overlapping statements of one account keep one book, and different IB accounts never touch.
With no original anywhere, it stays booked as a reversing trade and merge2 warns. A Questrade or RBC
reversal pairs with its original in any export of the same account; with none, the parse stops.
**Instead:** when the original is in no export (the export window starts after it), book the correction in
a `.tt` file.
**Code:** `src/taxjson/lib/trade_cancel.py`; `src/taxjson/lib/brokerages/ib_extractor.py` — `_ib_cross_trade_cas`, `_ib_cross_held_cas`

#### Identical rows in two exports are booked once

Exports carry no row id. The same row in two exports of one account is booked once, also when the files
overlap too little to prove they are copies (they share only that row); `tjs run` then prints
`Warning: ATTENTION: dedup: …` naming both files and the row. Two separate identical trades of one account
can only end up split across files when an export is cut up by hand. Rows of different broker accounts are
never collapsed. Identical lines in two `.tt` files are both booked.
**Instead:** if the ATTENTION line names two real trades, enter the second as a `.tt` line.
**Code:** `src/taxjson/bin/taxjson_sort.py` — `plan_dedup`

#### Canadian listings carry no venue

One Canadian security has one symbol whichever broker reports it: `ROOT.TO`, for TSX, TSX Venture, CSE and
Cboe Canada alike (RBC and Webull exports do not name the venue). A `.tt` line is read the same way
(`ABC.V` on a CAD line becomes `ABC.TO`). In a Canada project a `TOBASE` or `DISTINCT` line that writes
`ROOT.V` also covers `ROOT.TO` (tax-logic CA-XLIST-06); a `GLOBAL` line that writes `ROOT.V` splits the
pool, and `taxjson-lint-crosslistings` flags it (CANADIAN VENUE SPLIT). A CSE ticker that duplicates a
different TSX ticker would share its pool.
**Instead:** a price lookup that needs the venue uses a ticker.map `QUOTE` line
(`QUOTE SAMPLY.TO SAMPLY.V`).
**Code:** `src/taxjson/lib/brokerages/base.py` — `canonical_ca_listing`

#### Settlement calendars outside North America skip weekends only

The settlement lag follows the listing's market (`.L`, `.AX` and the North American suffixes, else the row
currency): North America T+1 since May 2024, T+2 from 2017-09-05, T+3 from 1995-06-07 and T+5 before; the UK, EU markets and Switzerland
T+2 from 2014-10-06 and T+1 from 2027-10-11; the ASX, NZX, Singapore and Tokyo T+2 from their own dates;
Hong Kong T+2. Any other market is T+3 before 2017-09-05 and T+2 after (no T+1 move and no era before T+3 modelled). Outside the
US and Canada only weekends are skipped, so a local bank holiday inside the lag can make a settle date a
day early. IB fills on Asian exchanges are dated and timed in the exchange's local time; IB futures fills
follow their venue's session only on CME Globex, the Montreal Exchange and CME's 24/7 crypto contracts
(`[ib_futures_sessions]` in taxjson/data/markets.toml): another venue's evening session keeps the Eastern
clock date.
**Instead:** where one day matters (a sale in the last days of the year, the edge of a 30-day window),
check the settle date against the broker's confirmation.
**Code:** `src/taxjson/lib/dates.py` — `market_of`; `src/taxjson/lib/market_calendar.py`

### Income and corporate actions

#### Stock dividends: $0 in Canada until the declared amount is added

Parsers book a stock dividend as a $0 purchase of the new shares. Canada: the shares enter the pool at $0
and count as an acquisition for the superficial-loss rule (tax-logic CA-STKDIV-01); the taxable amount is
the fund's declared amount, which no export carries, so the run prints an ATTENTION line (the run's year,
taxable accounts) until the cost is added. US: a pro-rata stock dividend is not income (§305(a)); the basis
is spread over old and new shares (§307) and the dates carry over (US-STKDIV-01). A taxable US stock
dividend (§305(b)) is not detected. An IB stock dividend paid in another security is not booked (an
`UNBOOKED` line asks for a hand entry). Received by an account that is short the security (US: the
account holds no share and a short is open; Canada: the account's own position), a stock dividend is the short
seller's to make good: the short grows by the new shares, its proceeds unchanged, and nothing is covered
(US-STKDIV-06, CA-STKDIV-02; no statute states the entry, so the run says it in an ATTENTION line). The
wash-sale and superficial-loss rules read the row the same way: nothing is acquired, and no loss is denied
against it, and `tjs find-missing-history`, the run's closing lines and the planning tools read it as the
engine booked it (the gains file's `stock_dividends_owed`) where the account's books agree: its gains
files hold, of the security, the units its rows give so read; where one holds other units, they list the
row as shares at $0, as before. In books pooled across Canadian accounts, the shares one account's short
owes are fewer pooled shares at the same cost, which raises the cost per share of another account's
holding (backlog TJ-5321, an owner's decision: TJ-5285). A row posted after the short that owed it was covered
(short on the row's ex-dividend date, no short at the pay date) is booked as no shares, by the run and by
those lists alike; what delivering the shares cost goes on the row's `.tt` line as `delivered_cost=AMOUNT`
(a cost of that short's cover; an ATTENTION line names the line until it is there). A row with no
ex-dividend or record date cannot be told apart and stays a $0 purchase, with an ATTENTION line where a
short was covered in the 90 days before it. `delivered_cost` is converted to the base currency at the
stock dividend row's date, with the row's other amounts, while it is booked on the cover's date; and the
FX-on-cash ledgers do not read it: the cash that paid for the delivery is in them only through its own
row. Where another of your accounts holds the security, the books pooled across accounts read the short's
cover as a purchase and do not book the cost (the account's own books do; the run says so).
**Instead:** Canada: add the declared per-share amount as a `[[distributions]]` entry in taxjson.toml (or
a `.tt` ADJUST); that raises the ACB only, and the dividend itself is reported from the T5/T3 slip.
**Code:** `src/taxjson/lib/pipeline.py` — `stock dividend of`

#### IB income rows carry no record date

In a Canada project a Canadian trust's distribution and return of capital are dated by the record date
Questrade and RBC print (s.104(13), s.53(2)(h); tax-logic CA-INC-DATE-TRUST). IB prints only the pay date
and labels a trust's distribution a dividend, so an IB distribution recorded in December and paid in
January stays in the pay year, and a January IB return of capital stays on its pay date (the run warns
and gives the two `.tt` ADJUST lines that move it to Dec 31). A Canadian issuer is recognised by its ISIN
or listing; split-share corporations come from a shipped list (`split_share_corporations` in
`src/taxjson/data/markets.toml`, changed with a ticker.map `SPLITSHARE` line), and a description naming a
split corp counts too.
**Instead:** compare the TAXABLE line of `tjs divs-sum` with the T3, which is authoritative; add any other
corporation that pays "distributions" to `[settings] corporate_distributions`.
**Code:** `src/taxjson/characterize/income_dating.py` — `trust_record_date`, `roc_record_date`

#### Payments in lieu: what the exports cannot say

In a Canada project a payment in lieu on a Canadian issuer's share paid by a Canadian dealer is an
eligible dividend (s.260; tax-logic CA-INC-03). The dealer comes from the IB statement's BrokerName; an IB
file without that header leaves it unknown and the payment ordinary income. A payment in lieu on a unit
the books show to be a Canadian trust's (its payouts labelled distributions) stays ordinary income; a
trust whose payouts no export labels as distributions is counted as a dividend.
**Instead:** the dealer's T5 is authoritative; compare with `tjs divs-sum` and `tjs dil-sum`.
**Code:** `src/taxjson/characterize/income_dating.py` — `pil_is_dividend`, `trust_units`

#### Foreign return of capital is only reclassified for IBKR

In a Canada project an IB "(Return of Capital)" from a non-Canadian ISIN is treated as a dividend (s.90(1))
unless `[settings] foreign_return_of_capital = "acb"`. Questrade and RBC rows carry no ISIN, and a `.US`
listing does not prove a foreign issuer, so their return of capital stays an ACB reduction; so does an IB
row without an ISIN, and every return of capital in a US project.
**Instead:** check a US issuer's return of capital on Questrade or RBC by hand against the slip.
**Code:** `src/taxjson/lib/brokerages/ib_extractor.py` — `_ib_dividend_roc`

#### US January fund and REIT dividends need a list

§852(b)(7) / §857(b)(9) put a fund or REIT dividend declared in October to December and paid in January
on Dec 31, but no export says which payer is a fund. A US project keeps the pay date, warns when a
January dividend has an October-December ex date (IB accruals) or record date (Questrade, RBC), and moves
the payments listed in `[settings] ric_january_dividends` to Dec 31 (tax-logic US-INC-DATE-RIC).
**Instead:** list each such payment; Form 1099-DIV is authoritative.
**Code:** `src/taxjson/characterize/income_dating.py` — `ric_prior_year`

#### Spin-off default

By default a spin-off is booked as a dividend at fair market value; the estimate then classifies it by the
new company's listing. A Canadian parent's tax-deferred spin-off (a butterfly or s.86 reorganization) has
no election of its own.
**Instead:** elect `rollover_s_86_1` with the allocated ACB, which moves cost the same way. The s.86.1 election to file is a foreign parent's only: the run's "FILING REQUIRED … when the parent is a foreign corporation" reminder does not apply to a Canadian parent's spin-off booked this way.
**Code:** `src/taxjson/lib/corp_actions.py` — `CANADA_SPINOFF`

#### IB stock-plus-cash mergers are not booked

An IB merger that pays shares and cash (`WITH <id> 1 for 2 AND USD 5.00`), or any merger row the parser
does not recognise, becomes an `unsupported` corporate action: `tjs run` stops (exit 3) naming it. Cash
takeovers are booked as sales and share-for-share mergers go through the merger election.
**Instead:** record the exchange by hand in a `.tt` file and elect the event `ignore`.
**Code:** `src/taxjson/lib/corp_actions.py` — `_ib_unsupported_events`

#### A partial share-for-share exchange moves the whole position

A cost carry-over (Canada's s. 85.1 rollover, the US §368(a) reorganization, a sheltered account's merger)
is booked as a rename of the whole position. It has no limit for the quantity exchanged, so when the broker
exchanged only part of what the account held, the shares kept are booked as the new security too: both
positions and the later gains are wrong. `tjs run` warns ("moves all 20 shares held, but only 10 were exchanged")
and `tjs sanity` shows the two positions off. A Questrade exchange (`MGR` rows) of part of a holding is left
UNBOOKED instead; so is one (Canada) while another taxable account keeps old shares, or on a day the old
ticker was traded: the carry-over would move those shares too. Where a `.tt` SPLIT of the old ticker, a transfer
of it or an earlier exchange into it is in the files, how many are held is not counted, and the rows stay
UNBOOKED, whole holding or not: the message names what it was. A merger of everything held is not affected.
**Instead:** elect the event `ignore` (not where its rows are UNBOOKED) and book the exchange by hand in a
`.tt` file, at the cost of the shares exchanged (20 held at 200, 10 exchanged for 5 NEW):
```
BUYSELL 2025-06-02 10:00:00 OLD.TO -10 CAD 10 100 0
BUYSELL 2025-06-02 10:01:00 NEW.TO 5 CAD 20 100 0
```
Lines that book UNBOOKED rows end with the rows' `row=` keys, in a `.tt` file of the account whose export has them,
and need no `ignore`.
The sale shows on the gains report with no gain, and the shares kept keep their cost. In the US a purchase
booked this way starts a new holding period: the old purchase dates are not carried over.
**Code:** `src/taxjson/pipeline/inputs.py` — `_warn_partial_carryovers`; `src/taxjson/lib/corp_actions.py` — `_emit_basis_carryover_rename`; `src/taxjson/lib/exchanges_by_hand.py` — `_kept`, `_trade_on_the_day`, `_kept_elsewhere`

#### Share exchanges and the superficial-loss rule

A Canadian share exchange explicitly elected as a cost carry-over (`rollover_s_85_1_5`,
or a registered account's `sheltered_default`) acquires the received shares on the exchange
date for the superficial-loss test. The received units count within the loss's 30-day
window only while the substituted property is held at day 30. A denied amount enters the
taxable replacement pool's ACB immediately after the exchange, or after the loss sale if
later; a registered account's replacement causes a permanent denial. A pure ticker
change acquires nothing. The acquired company's old shares and the acquirer's shares are
distinct property, even though their cost carries over. See
[ITA s.85.1(5)](https://laws-lois.justice.gc.ca/eng/acts/I-3.3/section-85.1.html) and
[the superficial-loss definition](https://laws-lois.justice.gc.ca/eng/acts/I-3.3/section-54.html).

The partial-exchange limit above still applies; a merger whose accounts received
different ratios gives each registered or affiliated account the shares it received
(CA-SL-07), with or without an exchange election, the taxable pool the
holdings-weighted ratio (CA-CORP-13). A registered or affiliated account's own row
says whether it exchanged its shares (the event's election where its row names none);
one with no row of its own takes the pool's ratio (below). If the taxable books hold
the old shares but only a registered or affiliated account supplies the exchange row,
the calculation stops: supply the taxable account's corporate action so its cost can
move too. A symbol change without an explicit exchange election remains a ticker
change; taxjson does not infer an acquisition from the new ticker alone.
**Code:** `src/taxjson/engine/ca/share_exchange.py` — `replacement_balances`, `place_acquisition_facts`, `exchange_for`; `src/taxjson/rules/corporate.py` — `is_share_exchange`, `SHARE_EXCHANGE_ELECTIONS`

#### A registered account with no row of its own of a merger at different ratios per account

When a merger's rows give the accounts different share ratios and a registered or affiliated account that
held the old shares has no row of the merger of its own, the shares it received are not known: the
superficial-loss rule counts them at the taxable pool's holdings-weighted ratio (12 held, 12.48 counted at a
weighted 1.04), with or without an exchange election, where that decides no filed figure. The run walks the
books again at the lowest and the highest ratio the rows give and stops where a loss's denied units or
amount, the part lost for good or a gain differ between the two, naming the `.tt` SPLIT line to add
(`SPLIT <date> <time> <OLD> <NEW> RATIO`, at the ratio its statement gives). A ratio outside the rows' range
is not tried. A listed call on the old shares through such a merger, open at day 30, keeps the pool's
ratio, with a Warning: no row states the contract's adjusted deliverable.
**Code:** `src/taxjson/engine/ca/share_exchange.py` — `replacement_balances`, `unread_deliveries`, `delivery_row`, `filed_difference`; `src/taxjson/engine/ca/taxrules.py` — `_refuse_unread_deliveries`; `src/taxjson/engine/ca/denial.py` — `_say_calls_through_merger`; `src/taxjson/lib/corporate_timeline.py` — `delivered_ratio`

#### Splits: rows that may be one split are booked as several

A broker writes a split's ratio from the whole shares it delivered, so two accounts' rows of one 3-for-2
can read x1.48 and x1.5, and a row can come days after another account's. The books count split rows by
CA-CORP-12 / US-CORP-13: a row at another ratio, more than 7 days after, or after a ticker change, is
another split, applied to every account's shares; rows at one ratio within 7 days are one split. Where the
rows also read as fewer splits (or as more), with other holdings, `tjs run` says a Warning naming both
counts, each account's units on each reading and what its statement settles: if the statement shows the
second figures, the filed figures of that security are wrong. No input line books the other reading, and
none is offered: each Warning ends sending you to the broker's statement for the units after each split.
A difference only in a registered account's units, which can move a superficial-loss (US: wash-sale)
count, is said in `tjs run --details` and `tjs sum --json` only. The run's closing block gives them one
line, after the other three checks' lines (call series, assignment delivery, Questrade split rows) and the
first of the block's lines to go: only where it is one line at the width and the block keeps within six
lines. `tjs sum`, `tjs estimate` and `tjs form-export` print one `! ` line for them
(`— tjs sum --details`), `tjs amt` relays the headline
(`Warning: tjs estimate: splits of 1 security booked on one of two readings the rows allow`; each finding
with `tjs amt --details`), and their `--json` carries each as a `split-reading` advisory in
`readiness.advisories`; the readiness verdict is unchanged. The check claims a reading only where its own
walk of each account's rows gives the units the books recorded. It cannot do that for most securities with
a ticker change (a split to another ticker, a rename) booked on different days or at different ratios in
different accounts, so there it claims nothing: "not compared" is said with `tjs run --details` and in the
advisory (`"compared": false`) alone, and the books are as computed.
**Code:** `src/taxjson/lib/split_readings.py` — `analyze`, `finding`, `CHECK`, `not_compared`; `src/taxjson/lib/split_identity.py` — `split_events`

### Engine scope: Canada

#### Superficial-loss attribution between a taxable and a registered account

When a taxable account and an RRSP/TFSA both buy the property inside the window and both still hold it at
day 30, which one absorbs the denial follows a fixed order (purchases after the loss in date order, then
those before it latest first), so the same loss can be permanent (registered) or deferred (taxable).
s.53(1)(f) prescribes no allocation and CRA has published none.
**Instead:** `tjs wash-sales` shows the purchase chosen; keep a `.tt` note of the attribution you intend.
**Code:** `src/taxjson/engine/ca/run_helpers.py` — `_sl_holder_rank`

#### A sale from a replacement's position before day 30 carries part of the denial

A denied loss is added to the replacements held at the end of day 30, from the later of their purchase
and the loss sale (CA-SL-09). A sale from that position in between carries its pro-rata share of the
addition, as any sale from one pool carries its share of the pool's ACB, though its units are not the
ones held at day 30, and its own loss can then be denied again (a second denial row). s.54 read strictly
would leave that sale at its own cost and put the whole amount on the shares held at day 30. The total
is the same unless that sale's own loss is denied onto a registered or affiliated purchase (that part
lost for good); a gain can move between years where the shares a denial lands on are sold in another
year. taxjson keeps the pooled reading.
**Instead:** `tjs wash-sales` lists both denials and the purchases each lands on.
**Code:** `src/taxjson/engine/ca/denial.py` — `_sl_landing_row`; `src/taxjson/lib/tax_logic.py` — `CA_SL_09`

#### RESP accounts are treated as affiliated

Every `type = "sheltered"` account counts as you for the superficial-loss rule. For an RESP that is the
CRA's position: the subscriber is affiliated with the RESP trust as a majority-interest beneficiary, a
question of fact, which given the subscriber's right to a refund of contributions and to accumulated
income payments the CRA expects in most cases (2010-0352921E5; 2012-0453181C6). So an RESP purchase held
at the window's end denies the loss for good, and so does a contribution in kind at a loss while the plan
still holds the shares on day 30: the plan's own acquisition is the replacement (CA-INKIND-03,
CA-INKIND-04). taxjson cannot tell a plan whose terms leave you no majority interest.
**Instead:** if your plan's facts differ, an `ALLOWLOSS` line for the sale (CA-SL-18) sets the denial aside.

#### An RDSP held for someone else, or a PRPP, is treated as yours

taxjson has no field for who a plan's beneficiary is: an RDSP or PRPP account is treated like your own
RRSP. Two cases probably deny too much:
- an RDSP whose beneficiary is neither you nor your spouse (a parent's plan for a child): a contribution in
  kind at a loss is nil, though s.40(2)(g)(iv)(A) reaches a plan "under which the taxpayer is a
  beneficiary", and a purchase in it denies your loss, though neither the child nor, very probably,
  the plan's trust is affiliated with you (s.251.1(1); 2012-0453181C6 names the beneficiary);
- a PRPP: a contribution in kind at a loss is an ordinary one (s.40(2)(g)(iv) does not name a PRPP), and
  the plan's acquisition denies it as a superficial loss, though a member of a pooled plan very probably
  holds no majority interest in its trust and is not affiliated with it (no CRA document says either way).

Both are rare: most RDSP issuers take cash only, and a PRPP is funded from pay.
**Instead:** a superficial loss (the PRPP, a purchase in the RDSP): an `ALLOWLOSS` line for the sale
(CA-SL-18). An RDSP contribution's nil loss has no line: adjust by hand.
**Code:** `src/taxjson/lib/in_kind.py` — `CA_LOSS_DENIED_PLANS`, `row_type`

#### Purchases by an affiliated person

A loss is also superficial when your spouse or a corporation you control buys the property within 30
days (s.54; in the US §1091 reaches a spouse's purchase). `taxjson.toml` accounts are `taxable` or
`sheltered`, and `tjs run` never reads anyone else's trades, so such a loss is allowed and nothing warns.
**Instead:** add the affiliated person's account with `type = "sheltered"`: the loss is then denied
(permanently for you, as s.53(1)(f) puts the cost on their shares). It also shows in the sheltered tables
as if it were your plan; read it as theirs (tax-logic CA-SL-04).

#### A loss across two unjoined listings is flagged, not denied

Two listings of one security (a TSX line and its NYSE line) are one property when ticker.map, tobase.map
(Canada), a `.tt` JOURNAL line or a transfer journal joins them. Otherwise a loss on one listing, with the
other listing of the same root bought within 30 days under an equal name (or one differing only in
voting-share wording), is a run Warning, a `tjs ticker-map --suggest` line and a `tjs run --strict` stop,
but the loss stays allowed. Different roots, other name differences, known depositary-receipt pairs and
`.tt`-only books are not flagged. A name match is evidence, not proof, so it never joins on its own.
**Instead:** answer each Warning with the `TOBASE` or `DISTINCT` line it names; `tjs tips --online` groups
different-root listings by issuer name.
**Code:** `src/taxjson/lib/xlist_loss_radar.py` (tax-logic CA-XLIST-05 / US-XLIST-04)

#### Look-alike funds are watched, never denied

A ticker.map `SIMILAR A B [C ...]` line (two issuers' funds on one index, a fund and its Canadian
wrapper) flags a loss on one with another bought in the window — on the run, in the checklist, in
`buy-check` / `sell-check`, `rebuy` and `wash-radar` — and changes no figure: s.54 reaches identical
property, which CRA does not read as another issuer's fund (IT-387R2), and §1091 substantially identical
securities, undefined for funds of different issuers. A computed denial for such a pair (a `deny=` mode
matching the two funds by value and moving the denied amount into the other fund's ACB) was considered
and not built: it would serve a filing position almost nobody takes, with a matching formula no
authority has written. The practical question is answered before the trade (`buy-check`).
**Instead:** to take the conservative position, wait out the window (`rebuy`), or adjust the loss by hand.
**Code:** `src/taxjson/lib/similar.py` (tax-logic CA-SL-20 / US-WASH-26)

#### `days_held` counts from trade dates

The days-held figure counts from trade dates while every other Canadian date is settlement-based. Canada
has no holding-period rule, but `tjs form-export` derives Schedule 3's year of acquisition from it, so a
lot bought on a late-December trade date that settled in January shows the earlier year (tax-logic
CA-DISP-07).

#### Carryover has no inclusion-rate adjustment for pre-2001 losses

The carryover ledger is at 100%, with the 50% inclusion applied on the T1A: right for losses after 2000. A
pre-2001 net capital loss (at a 3/4 or 2/3 rate) entered with `--claimed` is not rescaled (s.111(1.1)).
**Instead:** convert such a loss yourself before entering it.
**Code:** `src/taxjson/bin/taxjson_carryover.py`

#### reconcile-slips cannot read per-type-code T5008s

`tjs reconcile-slips` compares per security. IBKR issues one T5008 row per type code (SHS, OPC, WTS, FUT)
marked "Various", which cannot be compared, and a single broker's slip cannot be scoped to that broker's
sales when one account mixes brokers (the gains rows carry no broker). It reads T5008 / 1099-B only, not
dividend slips (`tjs slip-audit` checks T5/T3).
**Instead:** transcribe a per-security CSV from the slip.
**Code:** `src/taxjson/bin/taxjson_reconcile_slips.py`

#### Crypto transfer pairing: competing groups can require review

The matcher considers individual pairs, one send arriving as two deposits,
and two sends arriving as one deposit together. A complex overlapping set can
exceed the bounded matching search. The run and `tjs crypto-sends --write` then
stop rather than treating an unproved shortfall as a network-fee disposal.
`tjs crypto-sends` still lists the sends and IDs for review, without inferred
fees or stablecoin gains. Exclude a send known to be a gift or payment with
`--set ID=gift|payment --unpair`. The current manifest has no manual pairing
selection for ambiguous own moves; a history consisting entirely of competing
own moves can remain unsupported.

#### Canada: a crypto gift to a spouse or common-law partner is not modelled

`tjs crypto-sends` records `gift` as a disposition at fair market value for a
recipient who is not your spouse or common-law partner. It does not record the
recipient or implement the spouse/common-law partner cost rollover and election
out under ITA s.73(1). The listing warns when a gift is present, and the generated
gift sale's header states this limitation. Recording `self` instead would keep
the coins and their basis in your own books; it does not model the gift either.
**Instead:** review the transfer and subsequent sales with a tax professional
using [ITA s.73](https://laws-lois.justice.gc.ca/eng/acts/I-3.3/section-73.html).

### Engine scope: United States

#### US: specific-lot identification is not supported (FIFO only)

The US engine sells lots first in, first out (Reg. 1.1012-1(c)(1)). Specific identification and a broker's
other default (such as highest cost) are not modelled, so a 1099-B computed under specific ID will not
match per lot; year totals agree only once every lot is sold.
**Instead:** set the broker's lot method to FIFO, or reconcile by hand.

#### US: a short sale's term and constructive sales (§1233, §1259)

Stock short-sale terms now read the same-security taxable lots across all supplied own accounts
(tax-logic US-HOLD-01 and US-BASIS-05): young holdings and later purchases can make gains short-term;
older holdings at short-open can make losses long-term, within the statutory quantity limits.
Affected young lots restart their holding period at the earlier short close or their own disposal.
The engine uses only the security identities the books and ticker.map establish.

Still unsupported: spouse ownership under §1233(e)(2)(C), puts treated as shorts, arbitrage
exceptions, and constructive sales under §1259. An affiliated account can represent a controlled
corporation as well as a spouse, so its ownership is not guessed for this rule. Ordinary written
options keep their separate treatment.
**Instead:** reconcile these unsupported cases with the applicable IRS guidance and a tax professional.

#### US: a long and a short of one futures contract in one folder net together

The US engine keeps one lot queue per symbol. Two broker accounts' exports in one account folder, one long and one
short the same contract, net in the books, so a gain can land in the wrong year. The run warns.
**Instead:** put each broker account's exports in a folder of its own (`[accounts.NAME]`).

#### US: a crypto gift you gave cannot be booked

A gift is not a sale for a US donor, but the coins and their basis do leave you. taxjson has no way to remove lots
without a sale, so `tjs crypto-sends` refuses `gift` in a US project. Recording a gift as `self` is incorrect. In a US project for 2025 or later an unmatched
external `self` send is refused until receiving custody is supplied; earlier projects retain the
old inventory convention. `tjs checklist` reports the unsupported send.
**Instead:** work out the later sales of that coin by hand, and check them with a tax professional. Do not record the
gift as a `payment`: that puts a sale on Form 8949.

#### US: external crypto custody must be represented explicitly from 2025

An unmatched external `self` withdrawal cannot leave coins available for a later sale
at the sending exchange. A US project for 2025 or later stops on that decision, including
older withdrawals in its imported history. No taxable sale or disposal is invented.
**Instead:** use a separate receiving crypto account with matching transfer-in evidence.
Paired moves carry basis and acquisition dates. Automatic inventory for an unconfigured
external wallet remains unsupported; use a separate account for each custody location.

For projects from 2025, known Coinbase and Kraken exports in one configured taxable
crypto account are refused even when their transfers pair. Separate accounts are the
supported setup; automatic separation and wallet identities absent from the exports
are not provided. Multiple exports of one custodian, including Kraken Hybrid Earn,
remain supported.

#### §1256: year-end marking to market and the loss carryback are not implemented

Futures and broad-based index options run through the ordinary FIFO engine: a contract still open on
Dec 31 is not marked to market, and the §1212(c) election to carry a net §1256 loss back three years is
not modelled. The US filing outputs (`tjs form-export --form 8949` / `txf`, `tjs sum`'s FOR THE RETURN
block, the close-year lock) recognise them (plain futures, options on futures, a list of index-option
roots) and keep them off Form 8949, listing each with its P/L for Form 6781. The same list keeps their
losses outside the wash-sale rule (US-WASH-18): a re-purchase is flagged, never a disallowance. Form
6781's 60/40 split is modelled: the estimate, `tjs carryover` and the close-year lock take the year's
§1256 net as 40% short-term and 60% long-term (US-FUT-03). A lock closed before that split carries the
net all short-term; `tjs carryover` and the estimate say so.
**Instead:** fill in Form 6781 from your 1099-B (its marked-to-market figures for contracts open at year
end), and make the carryback election there yourself; the carryover then differs from taxjson's. An
index option whose root is not in the list is filed as an ordinary option: add it with a ticker.map
`INDEXOPT ROOT` line. A lock closed before the split: close that year again with `--force`.
**Code:** `src/taxjson/lib/futures.py` — `section_1256_kind`; `src/taxjson/lib/tax_estimate.py` — `section_1256_split`

#### US estimated taxes (1040-ES) are not modeled

`tjs instalments` models the Canadian instalment regime only and refuses in a US project. The US regime
(four due dates, the 90% / 100% / 110% safe harbours, the annualized-income method, the Form 2210 penalty)
differs in every detail.
**Instead:** use the Form 1040-ES worksheets; `tjs estimate` still gives the investment-income tax.
**Code:** `src/taxjson/bin/taxjson_instalments.py`

#### US AMT is not computed

Only the Canadian estimate has an AMT check. Under US AMT, long-term gains and qualified dividends keep
their rates, so investment income alone rarely triggers it; the usual triggers (ISO exercises,
private-activity bond interest) are not in broker exports. `tjs amt` refuses in a US project.
**Instead:** run Form 6251 with your full return data.

#### US: options as replacement property are advisory-only

§1091(a) covers "a contract or option to acquire". A call bought inside the window of a stock loss is
warned about, but the loss stays allowed (the Canada engine enforces its call rule).
**Instead:** treat the warning as an instruction and adjust the loss yourself.
**Code:** `src/taxjson/engine/us/option_scan.py` — `detect_option_replacement_matches`

#### US: §1091(e)(1) — a long sale after a short-cover loss is not a wash trigger

For an ordinary cover, only another short sale (§1091(e)(2)) registers as a replacement for its loss. A cover
that flips the position long, followed by a sale inside the window, leaves the cover loss allowed (tax-logic
US-WASH-19). Same-year totals match; the year and the 8949 code W can differ.
The preowned-property short-entry exception in US-WASH-05 separately matches qualifying
stock purchases as well as re-shorts; it does not implement the ordinary-cover long-sale trigger.

Cash covers use the recorded settlement date as closing delivery for wash windows and
section 1233 holding-period restarts; direct stock deliveries use the move date. No
separate actual-delivery field is provided. If those differ, reconcile actual delivery
evidence manually. Written-option closures retain their trade-date treatment.

#### US: a replacement bought and sold in the loss's own account before the loss does not wash it

An IRA purchase (US-WASH-11) or a purchase in another taxable account (US-WASH-22) washes a loss even when
sold before it. Within the loss's own account, a replacement bought and sold before the loss shares were
bought is not matched (US-WASH-21): applying the rule there would chain through every buy/sell cycle.

#### US: account-specific mergers interleaved with custody moves

Wash replacement units preserve account-specific merger ratios when custody at the
event can be established, including full, partial and multihop moves before an event
and moves after it. Interleaved or future moves that leave the event account unresolved
stop when the account choice changes the quantity factor. Uniform ratios remain
supported. Reconcile such losses with the transfer and merger records; the engine does
not reconstruct a general per-lot custody history.

#### Sub-micro quantity tolerance in the Canadian engine

A share or option position under 1e-6 units is read as flat (broker exports round share counts). One that
still carries a cost of a cent or more is a holding, bought that small, consolidated into it or the rest of a
larger position after a sale: it shows in
the inventory and its cost counts for the T1135, and a sale of it closes it at its cost instead of opening a
short (tax-logic CA-ACB-01). A coin's tolerance is relative to the quantities, far below that.

#### Sub-micro quantity tolerance in the US engine

A US row under 1e-8 units is left out, a lot residue of at most 1e-8 units is folded into the closing sale,
and a sale's excess of at most 1e-8 units opens no position; each case is named in a warning (tax-logic
US-CRYPTO-08). The effect is cents; rows under the tolerance that carry a cent or more are also a
conservation problem, in `tjs sum` and its `--json` readiness record.

### Estimate, instalments and AMT

`tjs estimate`, `tjs amt` and `tjs instalments` are planning figures, labelled as estimates in their
output and never filing numbers.

#### Non-eligible dividends are estimated as eligible

Canada: every Canadian dividend gets the eligible gross-up and credit; non-eligible dividends (small
business corporations, some REIT and LP distributions) are taxed higher, so the estimate understates them.
T5 box 18 capital-gains dividends named in `[[capital_gains_dividends]]` are taxed as capital gains; T3
trust allocations are not split by type. US: every dividend is treated as qualified (REITs, some foreign
payers and short-held shares are not). Brokers' exports do not carry the slip box.
**Instead:** use the T5/T3 or 1099-DIV for the return.
**Code:** `src/taxjson/lib/tax_estimate.py` — `CA_ASSUMPTIONS`, `estimate_usa`

#### Estimate classifies dividends by listing when the books carry no ISIN

The issuer's country comes from its ISIN when the books carry one (IB rows); otherwise from the listing
the dividend is booked under (`.TO` Canadian, `.US` foreign). In a Canada project tobase.map books a
known interlisted share under its home listing, so those are right; a pair the shipped list lacks, a
ticker.map line that keeps the two lines apart, or a depositary receipt is still classified by its
listing. The foreign tax credit uses the books' TAX rows (15% assumed only when there are none, and never on a spin-off's deemed dividend;
an RBC net-only dividend's TAX row is itself inferred at 15%, and the estimate says so), capped
at 15% of each security's foreign dividends and at the Canadian tax on them (forms T2209 and T2036), all foreign
dividends taken as one country's: a dividend classified on the wrong side moves both.
**Instead:** `tjs tips` flags a Canadian payer held on its US line when it sees the `.TO` line.
**Code:** `src/taxjson/cli/summaries.py` — `_issuer_facts`, `_issuer_split`

#### Credits, OAS recovery tax and AMT adjustments outside the books

The only non-refundable credit modelled is the basic personal amount: CPP/EI, the employment, age and
pension amounts and donations cannot be entered. There is no Old Age Security input, so the recovery tax
investment income can trigger is left out. The AMT check sees only the books and `other_income`: the
stock-option deduction add-back, donated securities and other credits are not modelled, so it can say
"not binding" when AMT binds. The printed assumptions line says so.
**Instead:** fold the effect into `other_income` / `--deductions`, or read the figure as
investment-income only.
**Code:** `src/taxjson/lib/tax_estimate.py` — `estimate_canada`, `_amt_canada`

#### FX on cash, slip gains and self-employment CPP/EI are not in the estimate

The estimate counts the books' sales and income only: the FX result on foreign cash (`tjs fx-cash`),
T3 box 21 capital gains (and T5 box 18 amounts not named in `[[capital_gains_dividends]]`) are not in it,
and the instalment schedule has no input for CPP/EI on self-employment earnings, which CRA adds to the
instalment amount. The output's assumptions line and the instalments `NOT MODELLED` note say so.
**Instead:** fold a material FX or slip gain into `other_income`, and add self-employment CPP/EI to the
instalments you pay.

### Foreign cash (fx-cash)

#### FX on foreign cash: ledger v2 limits

The default ledger (v1) is flagged NOT RELIABLE everywhere and never shows a reportable figure. Neither
ledger is part of what 1.0.0 promises ([upgrading.md](upgrading.md#what-100-keeps)): `tjs fx-cash`, the
`fx_cash_*` keys, the `.tt` cash lines (`FXCONV`, `CASHMOVE`, `CASHOPEN`, `CASHBAL`, `CASHBOOK`) and a
lock's `fx_cash_v2` part may change in any release while v2 is audited. The opt-in
ledger v2 (`fx_cash_ledger = "v2"`) refuses (NOT COMPUTED, each problem listed) rather than guess, so on
real books it needs `.tt` lines for what no export carries: a `CASHOPEN` for its first year, a `CASHMOVE`
for each deposit and withdrawal (or `fx_cash_inflow_cost = "spot"`), and a `CASHBAL` for every account
whose export has no balance (RBC, Questrade, Webull, Coinbase, a bank). It reads Questrade's FX
conversions, deposits, withdrawals and cash-only transfers, but no Webull or generic-importer cash event:
such an account is refused until its `.tt` cash lines are declared complete (`CASHBOOK <book> complete`).
IB's daily futures cash settlement is not modelled (an IB account holding futures at a statement end does
not reconcile); a futures commission leaves the cash on its own fill's date, and a close brings in its
P/L before commissions. A combined IB statement is one cash account. Rows from corporate actions,
crypto-for-crypto swaps and fees or rewards paid in a coin move no foreign cash; the cash a corporate
action paid (cash in lieu, boot) is ledgered. The ledger walks each account's day in trade order and
does not net a settlement day: a spend that overdraws at its place in the day is a borrow, and so is a
same-day move through three of your own accounts (a to b to c) when b's broker dates b's send before b's
arrival (a small FX result on the borrow).
**Instead:** use v2 only with those lines declared; it stays opt-in until it has been checked on real
books.
**Code:** `src/taxjson/lib/fx_cash_v2.py` — `build`; `src/taxjson/lib/cash_events.py` — `collect`; `src/taxjson/lib/cash_legs.py` — `_non_cash`

### Reports and project files

#### `<account>.sum` vs `<account>_wash.sum`

Each taxable account gets two summaries. `<account>.sum` is the account computed alone (no other account,
no sheltered context). `<account>_wash.sum` comes from one blended run over all taxable accounts (Canada:
one ACB pool per security across accounts, s.47; US: §1091 across accounts) plus the sheltered accounts
when there are any; it is written only by a full `tjs run`. **File from `<account>_wash.sum`.** The pair is
deliberate: comparing them shows which losses were denied only because of another account. Neither file
labels its role at the top. Their TOTAL PROCEEDS / TOTAL COST lines are the engine's signed figures (short
covers and written-option buy-backs count as negative proceeds), not Schedule 3 cells.
**Instead:** take Schedule 3 / Form 8949 figures from `tjs form-export` or the FOR THE RETURN block of
`tjs sum`.
**Code:** `src/taxjson/pipeline/stages.py` — `stage_account`, `stage_blended_wash_pass`

#### Futures are booked on their settled P/L

A futures fill that opens a position carries no money; the close carries the realized P/L (commissions on
both legs), converted at the closing leg's rate. So the `.sum` shows cost 0 and proceeds = the P/L,
holdings show an open futures position at cost 0, and Schedule 3 shows a gain as proceeds and a loss as
ACB, the way a broker's T5008 does. The P/L is realized at the close, not marked daily. A futures row
other than a trade (an opening balance, a transfer) stops the conversion. In Canada a close is against
the average cost of the contract's open positions of the same direction in all your taxable accounts
(s.47), so its gain can differ from the P/L that account's broker (and its T5008) shows; each account's
fills still close only that account's position. US books close partial positions FIFO within the
account, in trade-date order; §1256 is above.
**Code:** `src/taxjson/lib/futures.py`

#### T1135 sees only the brokerage books

`tjs t1135` sums the cost of the foreign property in the taxable accounts' books. Foreign property held
elsewhere (a foreign bank account, certificates, real estate, a debt owed by a non-resident) counts
toward the same $100,000 and is not seen; the report says "on these books", and "so far" until the year
has ended. Its cost amounts are the books' ACB: a transferred-in position with no history opened by an
`OPENING … cost=unknown` line has no cost and is flagged "cost understated" for the year, a sale included.
The category (CAT) is taken from the instrument: 2 for a listed security is right for a corporation's shares,
not always for a fund's or a trust's units, and only the units and funds the interlisted master knows are named.
A position held only short in the year (a written option, a short sale) is named, not listed: taxjson reads it as an
obligation, not property held (tax-logic CA-RPT-19). So is a security held at no time in the year with an income in it (a
dividend paid after the last sale): the income is on the return, not the form. A purchase the broker marks CLOSE with no
short in the files is read as a cover and not counted; the form names it, and says NOT SETTLED where the total would be over
the threshold with it. That total is worked out with all such purchases held together. For a Canadian
issuer's shares or options held abroad, at the pool's average cost, that is not always the most it can be, so with two or
more such purchases in the pool (or one in an account in Canada beside one of another security) the form says NOT SETTLED
whatever their size. A merger into shares held for a week or less
is read as a ticker change (one row). A Canadian issuer's shares and options held with a custodian outside Canada
(`custodian_country`) are counted at that account's share of the ACB pooled over every taxable account, by its units at
the end of each day: inside one day, the order of its trades and another account's is not followed.
The cash an account in the books holds outside Canada (a crypto account's, or one whose `custodian_country` is
outside Canada) is counted at its cost (tax-logic CA-RPT-20) only as far as the books give it: a foreign currency's
cost is the FX-on-cash ledger v2's, so where that ledger refuses the row's cost is unknown and the verdict is
NOT SETTLED until `tjs fx-cash --ledger v2` computes, unless the costs the books do state are over the threshold alone; Canadian dollars need an opening (a `CASHOPEN` line or a
statement balance) and the year's statement balances, else the account's cash is named as not counted, to add
by hand. The cash is read at the end of each day, a fall before the day's trades and a rise after them: money
that left and came back within one day is not seen. Interest credited on the cash is its row's income; a negative
INTEREST row is read as interest charged on a debit balance (margin interest, no row's income), so a reversal of
credited interest booked that way is not taken off the income.
**Instead:** add the property held elsewhere yourself; declare the real history of transferred-in shares;
check each property's category and set another with `T1135 SYMBOL COUNTRY CATEGORY` in ticker.map.
**Code:** `src/taxjson/bin/taxjson_t1135.py` — `build_report`, `property_category`

#### `tjs audit` and the gains traces show a row's own id

The id is printed unmasked so it can be pasted into `--id`. For most brokers it is a content hash, but a
Kraken row's id is the exchange's own ledger reference, which the Kraken parser's own messages mask.
**Instead:** review audit and trace output before sharing it (SECURITY.md).
**Code:** `src/taxjson/bin/taxjson_audit.py`; `src/taxjson/lib/trace_format.py`

#### Old per-purpose project files stop the run until migrated

`yf_ticker.map`, `crypto_ticker.map`, `ticker_extraction_overrides.txt`, `t1135.map`,
`amt_carryover.txt`, `claimed_losses.txt`, `capital_gains_dividends.map`, `distributions.map`,
`missing_history.json` and `phantoms.json` are no longer read: their contents now live in ticker.map,
taxjson.toml and `.tt` lines. While one is in a project, every command except `init`, `help`, `migrate`
and `checklist` (which lists it) stops naming it; there is no silent fallback. `tv_exchange.map` stops
nothing (nothing reads it).
**Instead:** run `tjs migrate`, check the result, then delete the `.migrated` copies it leaves.
**Code:** `src/taxjson/lib/migrate.py` — `legacy_files`, `legacy_message`

#### The intra-day FX rate is fetched silently

For a base currency other than CAD, a failed intra-day spot fetch (usually a closed market) prints
nothing; the historical rates are unaffected, and a failed historical download is warned.
**Code:** `src/taxjson/bin/to_base_curr.py` — `_spot_row`
## How the numbers are checked

The figures go on real returns, so correctness is checked in layers, not by tests alone.

- **The broker's positions are the outside check.** `tjs sanity` compares the positions the books say
  you hold with the positions in your broker's own export, account by account; `tjs run` ends with it
  when the year's `holdings/` holds positions snapshots (matched to their accounts without a setting). Every internal report can agree and still be wrong; this
  is the check that finds a stray fractional share or a split option class.
- **`tjs audit` is the authority.** It recomputes every sale from the parsed broker row through FX,
  ACB or FIFO and the superficial-loss / wash-sale decision, and ties each figure to the pipeline's
  saved gains; any disagreement exits 1. The other filing commands (`sum`, `carryover`, `form-export`,
  `t1135`) are checked against it.
- **22,000+ tests** (`scripts/ci.sh` prints the exact count): every fix lands with a regression test that
  failed before it. This figure is the one the deck and the website quote (`tests/test_deck.py`).
- **Property fuzzers.** Seeded generators build thousands of random books per run and check
  conservation, determinism and ordering laws (the engine, custody transfers, settlement-lag and split
  interactions).
- **Mutation testing** of both gains engines (the ACB pool and the superficial-loss window; FIFO lots
  and §1091 matching), so a boundary no test pins gets noticed.
- **`tjs tax-logic` is the spec.** It states every rule the engines apply, each with a stable id. Tests
  are tagged with the ids they pin, and the gate (`scripts/check_tax_rules.py`) fails on an unknown id,
  a test that mixes the two countries, or a new rule with no test. Canadian and US rules never mix: a
  one-country setting, flag or command is refused in the other country's project.
- **Independent reviews.** Eight review rounds, a security review of the public surfaces and two
  full-coverage audits of the whole codebase: adversarial reviews, hand-computed statutory scenarios,
  parser coverage against real exports, real multi-account books, the installer and the privacy gate.
  Every confirmed finding was reproduced, fixed and pinned with a test.
- **Nothing personal leaves the machine.** `scripts/check-pii.sh` runs in every gate and as the
  pre-push hook and fails closed; `tjs redact` strips the account numbers, names and contact details it
  recognises from an export (review the result before sharing it). CONTRIBUTING.md has the details,
  including what git itself publishes about you.
- **Filed-year locks.** `tjs close-year` snapshots a filed year; every later run recomputes it and
  reports any drift.

What the tests do not prove: they run on synthetic files and check that the code applies the rules as
written in `tjs tax-logic`. They are not an assurance that a rule is interpreted correctly for your
situation. `scripts/ci.sh` runs the whole gate locally (CONTRIBUTING.md).
