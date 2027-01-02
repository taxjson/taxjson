# Upgrading

This page says how to upgrade, what to do after, and every change that
asks something of you, release by release. Before 1.0.0 a release could
change a file's format, a command or a project's layout; what a release
keeps from 1.0.0 on is in [What 1.0.0 keeps](#what-100-keeps). The full
history is [CHANGELOG.md](../CHANGELOG.md).

## How to upgrade

```bash
tjs upgrade
tjs --version
```

`tjs upgrade` reads the releases, builds the newer release of your
channel as a copy beside the one in use, and makes it the default: what
`tjs` runs in every shell. The release you were on stays installed, so
going back is one command, and nothing of it is changed:

```
default: v3.5.0  (was v3.4.0; channel stable)
v3.4.0 stays installed.  Back: tjs default v3.4.0   Remove: tjs uninstall v3.4.0
What the release asks of you: docs/upgrading.md.  Compare in a project: tjs compare-versions v3.4.0 v3.5.0
```

Your projects are never touched by an upgrade; the next command you run
in one tells you if it needs something (a `tjs migrate`, a `tjs
update-tobase-map`). `tjs compare-versions vOLD vNEW` runs both
releases on a private copy of a project and shows what differs. When
nothing newer is out, `tjs upgrade` says so. A run that is going on in
another shell finishes on the release it started from.

**A release that has no `tjs upgrade` yet** (v3.3.0 and older): re-run
the installer line you installed with. It runs the installer of the
release `stable` names: once that release has `tjs upgrade`, the line
does what the command does (it converts the install, below); while
`stable` is still an older release, it upgrades that install in place
as before.

```bash
bash -c "$(curl -fsSL https://taxjson.com/install.sh)"
```

**An install made before the copies** (one checkout in
`~/.local/share/taxjson`, linked into `~/.local/bin`) is converted by
its first `tjs upgrade` (or by the installer line of a release that has
the command): its release, or the channel's newer one, is built as a
copy and made the default, and the launchers take the place of the
links. **The old folder is left where it is, untouched**: nothing of it
is ever removed by an upgrade. The closing lines say where it is, that
`tjs` no longer runs it (or which `tjs` still does, and how to end
that), and the line that removes it once you want it gone: `tjs
uninstall --older-install`, which shows what the folder holds beside
the release's own files and then asks. `tjs versions` keeps showing it
until then. If the
installer remembered `dev` or a pinned version as your channel, it
says, before it builds anything, which channel it follows instead
(`latest`, `stable`). The details: [`tjs upgrade`](commands.md#tjs-upgrade).

**Channels.** `stable` (the default) is the release that has held up;
`beta` the one being tried; `latest` the newest release, as soon as it is
tagged. `stable` and `beta` are named in
[`channels.json`](../channels.json) on `main`; `latest` is always the
newest `vX.Y.Z` tag. `tjs upgrade beta` (or `stable`, `latest`) follows
that channel from now on: the choice is remembered in
`~/.config/taxjson/channel`. `tjs upgrade vX.Y.Z` goes to exactly that
release, once, forwards or backwards, and leaves the channel: a version
is never remembered, so the next `tjs upgrade` follows the channel
again. A channel never moves the default backwards (name a version to
go back). Only an annotated release tag on `main`'s history is
installed. A new install picks its channel on the installer line (after
`_`: `bash -c "$(curl -fsSL https://taxjson.com/install.sh)" _ --channel
beta`, or `TAXJSON_CHANNEL=NAME`). `tjs channels` shows where every
channel points; `tjs upgrade --dry-run` says the release it would go to
and what it would do, and changes nothing. The fetch plugin, the extras
and the Python are fixed when a copy is built, and an upgrade builds the
next copy as the default was built (`TAXJSON_EXTRAS=fx,xlsx`, a
left-out fetch plugin and a named Python carry forward; given again,
they win). To change them for the release in use: `TAXJSON_EXTRAS=fx,xlsx
tjs install vX.Y.Z --rebuild`. The installer leaves alone a `taxjson` or `tjs` in `~/.local/bin`
that is another program's, with a note. How releases are cut:
[releasing.md](releasing.md).

## Switching versions

Several releases can be installed at once, each a complete copy in its
own folder, and switched for every shell, for one shell or for one
command: to go back to a known good version, or to compare what two
versions compute.

```bash
tjs channels all                 # the releases
tjs install v3.1.0               # a complete copy of exactly v3.1.0
tjs install stable               # ... or of the release a channel names now
tjs versions                     # what is installed, the default, what this shell runs

tjs default v3.1.0               # every shell runs v3.1.0 from now on
tjs default                      # which release that is

eval "$(tjs use --init bash)"    # once, in ~/.bashrc (or zsh, ~/.zshrc)
tjs use v3.1.0                   # this shell runs v3.1.0
tjs use                          # back to what every shell runs

TAXJSON_VERSION=v3.1.0 tjs sum   # one command on v3.1.0

tjs uninstall v3.1.0             # remove the copy
tjs compare-versions v3.1.0 v3.3.0   # what the two releases' runs write differently
```

- **A version command is typed alone on its line.** `install`,
  `versions`, `use`, `default`, `upgrade` and `uninstall` (and
  `channels`, `promote`) are run by one taxjson for all the copies, the
  manager.
  Typed first on a line, through the launcher or in a switched shell,
  the line is handed to it. Typed anywhere else on a line (after
  another command, in a chain), it is refused, exit 2, nothing run: a
  copy, which may be an old release, never installs, removes or
  switches versions for itself. `tjs help install` is help, not an
  install.
- **Comparing two versions: `tjs compare-versions A B`**, in the
  project. It copies the project to a private temporary folder, runs
  `tjs run` there with each version (offline, with a copy of your rate
  caches), lists the files of the run's reports, books and exports
  that differ with the values that moved, and removes the copy. Your
  project folder is not written. Only what `tjs run` writes is
  compared: a figure a command computes when it runs (`tjs sum`, `tjs
  gains-cra`, `tjs t1135`, `tjs estimate`, `tjs form-export`) is not,
  so check those in a copy by hand when a release changes them. Exit 0:
  nothing differs; 1: something does; 2: a version is not installed or
  a run failed (nothing is then shown as a comparison). `default` names
  the default's copy.
- **One project copy per version, by hand.** Never run two versions on
  one project folder yourself (`tjs default`, `tjs use`,
  `TAXJSON_VERSION`): each rewrites `work/` and `reports/`, and the
  newer one may migrate files the older cannot read. To work in an
  older version, copy the project (`cp -a 2025 2025-v3.1.0`) and run
  that copy with it.
- **Where things are.** The versions folder,
  `~/.local/share/taxjson-versions` (`TAXJSON_VERSIONS_DIR` names
  another), holds:
  - `vX.Y.Z/`, one folder a copy: a full install of that release tag
    with its own virtualenv, built from that tag's own locks by the
    installer of the taxjson you run (`install.sh --add`), and its
    `bin/` folder of small launcher scripts (the shims);
  - `default`, a one-line file: the release every shell runs;
  - `manager`, a one-line file: who runs the version commands;
  - `.repo`, a mirror of the repository, through which the releases and
    the channels are read (a cache: it can be removed);
  - lock folders while an install or a change of the default runs.

  `~/.local/bin/tjs` and `taxjson` are the launchers: two small scripts
  the installer, `tjs upgrade` and `tjs default` write, which run the
  default's copy.
- **Pinned.** A copy is only ever its version (the marker file
  `.taxjson-pinned` in its folder): no upgrade changes it. A newer
  release is built beside it (`tjs upgrade`, `tjs install`). `tjs versions` says
  when a copy's checkout is no longer its tag (`modified`, `moved`),
  when it is `broken` (`tjs install vX.Y.Z` builds it again in place),
  and when the repository no longer has that release as it was
  installed (`withdrawn`, `tagged again elsewhere`).
- **Run through shims.** `tjs default`, `tjs use` and `TAXJSON_VERSION`
  run a copy through its `bin/` folder: small scripts for `tjs`,
  `taxjson` and the `taxjson-*` tools, written by the installer. Your
  `python3` and `pip` do not change, and `tjs use` back leaves PATH
  exactly as it was.
- **Nothing silent.** A version that is not installed is refused, with
  the `tjs install` line: neither `tjs default`, `tjs use` nor
  `TAXJSON_VERSION` ever runs another version in its place, or installs
  one for you. A copy whose files were changed since the install
  (`modified`, `moved`) is refused too. A default whose copy is gone
  runs nothing and says so.
- **An install in the old layout** (the one-line installer's: one
  checkout in `~/.local/share/taxjson`, linked into `~/.local/bin`,
  upgraded in place by re-running the installer) works as before, and
  `tjs install`, `tjs versions`, `tjs use`, `TAXJSON_VERSION`, `tjs
  uninstall` and `tjs compare-versions` work beside it. What it cannot
  do yet: `tjs default` refuses there, because `~/.local/bin/tjs` is
  that install's link and is not replaced; `tjs versions` shows
  `default: none set` and what `tjs` on PATH is. When that install is
  itself a release from before these commands and no copy is in use, it
  knows no `TAXJSON_VERSION` and runs itself: keep it on a release that
  has `tjs versions`.
- **Old releases** know none of this and need not: the marker, the
  versions folder, the shims and the switching all work from outside
  the copy. An old release run this way still behaves as it did (its
  own messages, its own formats). What it cannot know, its shims do:
  with one in use or as the default, `TAXJSON_VERSION` naming another
  version runs that one (or stops), the version commands go to the
  manager, and its own `deploy` refuses.
- **Shells and systems.** Linux and macOS (and WSL). `tjs use` switches
  bash and zsh; in another shell, name the version for one command
  (`TAXJSON_VERSION=vX.Y.Z tjs ...`; fish: `env TAXJSON_VERSION=vX.Y.Z
  tjs ...`). Windows itself is not supported: the installer is a bash
  script and the commands stop with exit 2 there. `tjs install` needs
  git 2.20 or newer and a `ps` that knows `-o lstart=` (procps, or the
  BSD `ps` of macOS).

Every detail: [commands.md](commands.md#tjs-install).

## After an upgrade

In each project you keep working in (each year folder):

1. Run `tjs checklist`. Its set-up section says when the installed
   taxjson is newer than the project's last run, and names any step the
   upgrade opened (a migrate, a tobase.map update).
2. `tjs run`. A command that stops with "run `tjs migrate`" means an
   old file format: `tjs migrate --dry-run`, then `tjs migrate`.
3. Canada: `tjs update-tobase-map` lists what a newer interlisted list
   changes; `--write` applies it.
4. A filed year: `tjs check-filed` (or the year's `tjs run`) says whether
   the new release moved any filed figure (`filed <year> DRIFTED`). An
   engine fix that moves a filed year is a candidate for an amendment, not
   a silent change.

## Changes that ask something of you

Newest first. Each says what changed and what to do. Releases not listed
needed nothing.

### v5.2.1

- **Interactive Brokers, several broker accounts under one label (`combined_broker_accounts = true`): trades and income alike in two of the accounts are read once each.** Where two accounts hold a trade, dividend or tax row alike in second, symbol, quantity, price and amount, and their statements overlap (each account's own beside one listing both, two listing both at different detail levels), a re-run can remove a row booked twice or bring back one that was dropped: 30 units become 20, 10 become 20, 15.00 of dividends 10.00 in the examples of the troubleshooting entry (TJ-6116, TJ-6274, TJ-6275, TJ-6276, TJ-6278). Such rows' `[fill #N]` marks, and with them their ids in work/, can change. Run `tjs run`, then `tjs sanity` and `tjs check-filed` for a filed year. Where the statements do not settle how many such rows each account has (the entry lists the cases), nothing moves.
- **Interactive Brokers: a fill cancelled in part is no longer booked a second time whole.** With a statement that holds IB's cancellation (`Ca`) of part of a fill beside an overlapping statement of the account exported before it, a re-run drops the older statement's row of that fill: 18 units become 8 in the example of the troubleshooting entry (TJ-6149), and the cost, gains and cash with them. Only where every statement of the label names one and the same broker account and nothing else can be meant (the entry lists what is left as it was). Run `tjs run`, then `tjs check-filed` for a filed year.
- **Interactive Brokers: take out a `.tt` line you added for a trade the run called a copy.** Before this release, a purchase or sale of one broker account that was alike to another account's, under one label, could be dropped as a copy, with the warning "Duplicates: a.csv and b.csv both hold 1 identical row(s) … Booked ONCE (read as the same row exported twice). If they are separate trades, book the missing one as a .tt line". If you added that `.tt` line, the re-run books the statement's row again and your line beside it: the trade is in the books twice. The run names the line ("Duplicates: margin_extra.tt line (…) repeats the exported row in b.csv … so BOTH are booked. If the .tt line is that trade, delete it"): delete it from the `.tt` file, then `tjs run`; `tjs trades` for the day shows one row for each account's trade, and `tjs sanity` the holding against the statements'.
- **Interactive Brokers: a new warning, "the same order may be booked twice".** Where one statement lists an order's row and another its executions, and one of them names no detail level (no `DataDiscriminator` column), both were booked with nothing said, and still are: the figures do not move. The run now names the two statements, the security and the day (TJ-6128, TJ-6277). Check the holding with `tjs sanity`; if it is doubled, export both statements again at one named detail level (Order).
- **Interactive Brokers: a trade whose execution id one export leaves out is booked once.** Where another statement lists the alike trades with their ids, a re-run removes the row booked beside its copy (three alike purchases become two), unless one of the statements holds a cancelled trade (`Ca`) of the security (TJ-6629). The rows' `[fill #N]` marks, and with them their ids in work/, can change. Run `tjs run`, then `tjs check-filed` for a filed year.

### v5.2.0

- **A day two downloads of one account both hold is booked in the downloads' order.** Where the file named first held only some of the day's trades, a re-run can change the order of trades with one clock time (Questrade, RBC and Webull print none), and with it a gain, a denied loss or the cost held (TJ-6290). Run `tjs run`, then `tjs check-filed` for a filed year. A new ATTENTION (its line says "rows of one moment" or "a trade of one moment") names the trades the downloads do not settle, which stay in the order they were booked in: add one download that covers the whole day and at least one other day with trades (a download of that day alone does not show which way it lists its rows), or put one new download in place of the files the line names, covering every day and every broker account they hold (a file only taken out takes its other days with it). A day on which two broker accounts of one folder trade a security, or two tickers your ticker.map joins as one, is booked by the file names as before, with no line.
- **Crypto on two exchanges in the hour the clocks repeat:** trades of one coin a second apart can change places (TJ-1270), and the gain with them.
- **Coinbase, Kraken: `tjs cash`, `tjs fx-cash --ledger v2` and `tjs t1135` can refuse** a cash row with no ID beside a row of another amount one second away in another export (TJ-6286), once `tjs run` has read the exports again. The message says what to do for one row, and for two.
- **Coinbase: a trade in two exports of different layouts is read once.** An account with an older export that has no ID column (or blank IDs) beside another export of the same dates held those trades twice; a re-run removes the second copy, with its units, gains, income and stablecoin cash (TJ-6376, TJ-6462). `tjs check-filed` says whether a filed year moved. A row that agrees with one of the other export in all but an amount, or but for seconds, now stops the run and names both: say which it is (docs/troubleshooting.md).
- **Coinbase, Canada: a Convert into or out of a stablecoin is booked at what the stablecoins were worth.** The proceeds rise by the fee where the row's Subtotal is what was received, and the cost falls by the fee where the Subtotal is what was spent (TJ-6461). A new ATTENTION line names the rows that do not show which; their figures do not move.
- **Coinbase: converts, and exports that leave something out.** A re-run removes a security named after a currency (CAD) that a Convert had bought, and adds the conversion to `tjs fx-cash` (TJ-6463). A Convert with no fee stated can cost a few dollars more, its Total's gap (TJ-6464). A coin converted into or out of a currency can move by its fee: a purchase whose Notes name the Subtotal costs the Subtotal (200.00, was 205.00 with a fee of 5.00), and a sale whose Notes name the Subtotal less the fee fetches that (195.00, was 200.00). In a US book the coin goes at the money the Notes name: a sale the fee used to come off rises by it (200.00, was 195.00), and a purchase for the Total takes it in (205.00, was 200.00). Where the Notes name any other amount an ATTENTION line names the row, and in Canada its figure stays. Run `tjs check-filed` for a filed year. An export with no `Price Currency` column whose rows name another currency now stops: add the column (TJ-6474). A Receive from Coinbase Earn is now UNBOOKED, and stops `tjs run --strict`, until a `.tt` line books it; where you entered it already, add the `row=` part of the message to that line (TJ-6544).
- **Kraken: fees in coins.** A trade between two codes of one coin that took a fee now sells the fee's coins (TJ-6468). A ledger row with a negative fee in a coin now stops the parse, and says what to do (TJ-6469).
- **Questrade: three readings that move figures.** `tjs run`, and `tjs check-filed` for a filed year.
  - A dividend reinvestment, a stock dividend or a cash in lieu reversed and posted again on one day keeps the later row, not the first, where the clocks (in an export that shows that whole day) or the payment dates in the Descriptions tell the two apart: a sale between the two dates moves its cost and gain (TJ-6532; 40.00 and 20.00 become 50.00 and 10.00 in the changelog's example). An ATTENTION line names the reversals whose row the export does not tell, or whose payment a second broker account in the exports also holds; those do not move.
  - A file of two downloads pasted together with the columns in two orders is read right (TJ-6470). One whose second header lacks a column (other than the account's, at its end) or names one twice now stops the run: save each download as its own file.
  - A trade priced in Canadian dollars and settled in US dollars costs the US dollars paid (TJ-6471; 353.50 where it was 505.00). A US-dollar row with an EXCHANGE RATE that does not say which currency its price is in now stops the run: enter that trade as a `.tt` line.
- **`tjs sanity --json` and `tjs find-missing-history --json` have a new key, `unbooked_rows`** (TJ-6645): the rows the last run left UNBOOKED that are of a security listed. Nothing else in them moves.
- **Questrade: two new kinds of Warning, no figure moved.** `tjs run` names two listings of one company name that are booked as two securities (TJ-6315), and payments that may be another listing's (TJ-6302): docs/troubleshooting.md.
- Canada: with an ADJUST that raises the cost (a notional distribution) dated after the position was sold, and a short sale as the next trade of the security, the short's cover no longer books the amount as a gain (TJ-6414). In the item's book the gain is 40.00 where it was 90.00. The amount is in the cost of the next purchase, or `tjs sum` says it waits. Run `tjs run`; where the short was covered in a filed year, compare that year's gain with the one filed (`tjs check-filed`).
- Canada: `tjs sum`, `tjs form-export` and `tjs gains-cra` now read a year not ready (`readiness.complete` false, a `conservation` issue) where a return of capital or cost adjustment of that year is on a security the files never bought, never bought as many units of as the row names, or hold under a new ticker since a rename (TJ-6541), and in a later year where units it belongs to are held into the year or sold in it, at a cost it makes wrong. No figure moves. The issue's `fix` says what to add, and `tjs find-missing-history` lists the missing purchases (`affects` rows of the new `section` `cost_row` in `--json`). `readiness.advisories` has a new `kind`, `cost-adjustment`: such a row in no figure filed for the year.
- Canada: `tjs run` may give a Warning `Assignment delivery:` for an option in US dollars where it gave none: the figure by the strike in US dollars beside the books' (TJ-6417). No figure moves, and it can come for books that are right: check the broker's statement (its troubleshooting entry).
- **`tjs run` stops on a `.tt` file that only repeats another one of its account** (TJ-6282): a copy, or an older conversion kept beside the newer. It was booked twice with an ATTENTION line. Delete the file the message names (of two, the one whose lines say less); if its lines are other trades alike in every figure, write them a second time in the file that stays. A year filed with the copy in the folder counted each of its trades and payments twice: after the run, compare it (`tjs check-filed`). `tjs check-tt` names such a file too, exit 1.
- `tjs run` can stop at the corporate actions where an elections file saved by an older release holds two elections for one event, one for a security a `DISTINCT` line kept apart and that line is gone (TJ-6293). Answer with the `tjs elections <account> --set` line it prints. The other security's election applied before: the event's gain can move.
- The filing commands refuse, and the views say not clean, when any file of `work/` they read is not as the last run left it, not a gains file alone (TJ-6075): run `tjs run`. In `--json`, `books_state.problems` can have the new `kind` `files-replaced`; a reader that keeps a list of the kinds adds it.

In Canada, these move a gain, a cost or a loss denied for good in the books they describe; run `tjs run`, and `tjs check-filed` for a filed year.

- An option split between its write and an assignment of part of it, under `option_premium_timing = "grant"` (the default) (TJ-6412): the write's gain comes back for the contracts not assigned (200.00 written, split into 2, 1 assigned: 100.00 more), in the year of the write, which can be a filed one. After a consolidation only the write's contracts change.
- A ticker that was one company's and then another's, with a superficial loss near a rename (TJ-6410). The denied loss goes to the cost of the company it is a loss of, where it went to the other's: the first company's, where the ticker was renamed again after the second took it; the second's, where the first company's new ticker was renamed again later.
- A ticker that passed from one company to another in one day (ZWQ.TO becomes ZYQ.TO and ZXQ.TO becomes ZWQ.TO), with a loss of either company (TJ-6410): the superficial-loss rule took the two for one. A loss can become denied, or denied for good, where the replacement was bought under the ticker the second company left (200.00 in the example of the troubleshooting entry), or be allowed where only the other company's shares were bought; the units held at day 30 and the cost the denied loss joins move with it. This is so where an account held the shared ticker from more than a week before the day up to it. Elsewhere the rows leave open one company or two: the figure stays, or moves by the first rule above, and where a loss turns on it a Warning (`Two renames:`) names the first: check it by hand.
- A sale in several fills, one of them a loss only once an earlier denied loss is in its cost, with a registered account's purchase in the window (TJ-6409): the part lost for good and the cost of the shares held move (300.00 to 200.00 and 562.50 to 662.50 in the example of the troubleshooting entry).
- Shares sold past zero by an order the broker codes `C;O` in two fills with the stock in another account too, or two puts assigned beside one delivery an `OPENING` line replaced, in books with a denied loss later on (TJ-6411, TJ-6416): the gain is the one the same books gave without that loss.
- With `fx_cash_ledger = "v2"`: US dollars brought in with `cost=` into an account that owed US dollars (TJ-6524). The currency's gain and the debt's are two figures, the exemption is the currency's alone, and the year's figure can move by up to 200.00 for it. The ledger needs a rate for that day now.
- A project opened (`tjs opening`) from a holdings file that held a reinvestment paid in US dollars on a Canadian listing (TJ-6431): the file's cost was at the trade date's rate. Run `tjs run` in the older project and correct the `OPENING` line.
- **Rows before March 2017 with no Bank of Canada noon rate make the books not clean.** `tjs run` converts them at another source's rate, as before, and now names them, and the filing commands, `tjs sum` and `tjs estimate` refuse the books until a run online gets the noon rates (TJ-6525). A project an older release ran without them can turn so at its first run: run it online.
- A registered account's replacement shares moved in the window (TJ-6491, TJ-6492): a loss allowed because the shares were in transit on day 30, or had gone to an account your files do not show, is now denied for good (400.00 in the examples of the troubleshooting entries). For the second, `tjs run` names the transfer and each loss: if the shares were sold at the other broker by a day 30 it gives, add that account to the project (the troubleshooting entry has the lines). `tjs wash-radar`, `tjs sell-check` and `tjs harvest` count those shares as held too, and shares moved between two of your registered accounts; in the radar's JSON a `rescue` entry has `sent_out`, the units of its `qty` that are outside your files. A book where a registered account was ever short by day 30, or where a taxable account got shares by a transfer within 75 days of the loss (a withdrawal in kind, an arrival at its book value, a purchase entered in a `.tt` file), keeps its figures; so do shares sent that arrivals of another number, ones posted before the transfer, or ones netted with another registered account's own transfer out, could have taken.
- A split while a taxable account was short, marked as such: part of the cover is no longer a replacement, and a loss denied because of it is allowed (40.00 in the example).
- A loss on a preferred share, a warrant, a right, a debenture or a note, with a call on the company's common shares bought in the window and no common shares in the books (TJ-6496): no longer denied; in a US book, no longer flagged. Where the books hold one class share and such a line of one root, a call on the root now replaces the class share, and its loss can become denied.
- A contribution in kind to a plan outside the project (`plan=` on the `INKIND` line) of a contract smaller than 100 shares (TJ-6497), or of shares that split before a declared withdrawal (TJ-6498): less, or none, of a loss near it is denied for good.
- A compensation payment (a positive `ADJUST`) in an account that is short and holds none of the shares, while another taxable account holds them (TJ-6526): the cover's gain falls by the payment, and so does the cost of the other account's shares.
- An IB order coded `C;O` whose first fill took the position past zero, with more fills of the same time (TJ-6591): the next closing trade has its gain or loss (0.00 to 25.00 in the example), and the position left its own cost.
- `option_replacement_warnings` in the gains JSON can hold a new `rule`, `older_call_vs_loss` (TJ-6504), and `transfers_in_loss_windows` a new `kind`, `out`, with `day_30`, one record for each transfer and loss (TJ-6492). In a denied loss's `wash_window`, a transfer row has `transfer`, and `held_outside` gives the units taken as held outside the files. An open flag keeps the checklist's wash-reviewed step open until you decide it.
- **Form T1135: the year's maximum, and the verdict, can move.** `tjs t1135` works from the same books, so `tjs run` once and compare its verdict with what you filed, for each year you filed or decided not to:
  - **More is counted** where an account with a `custodian_country` outside Canada held options on Canadian issuers (TJ-6509), or shares beside a marked short of the same shares (TJ-6507) or after a sale marked CLOSE of a position from before the files (TJ-6520). "No T1135 required" can become FILING REQUIRED. Canadian shares sold there marked CLOSE, with no purchase in the files, are a row of unknown cost: "no T1135 required" can become NOT SETTLED. So can the years before the sale: shares sold so in 2026 were held all of 2025 at a cost the files do not give, so 2025 is NOT SETTLED too, where that account's files begin before 2026.
  - **Less is counted** in such an account where a purchase marked CLOSE covered a short from before the files (TJ-6520), if another of your taxable accounts held the same shares: the units covered were counted as held there. FILING REQUIRED can become NOT SETTLED, or "no T1135 required" where the total stays below the threshold with those purchases held too.
  - **"No T1135 required" can become NOT SETTLED** in any account, for any foreign property, where a purchase marked CLOSE (IB codes C and C;O) closes no short in the files and the total would be over the threshold with it, or, whatever their size, where a Canadian issuer's security held in an account outside Canada has two or more of them in its pool, or one in an account in Canada beside one of another security (TJ-6520). The books never counted such a purchase, and nothing said so on the form. Each is now named, whatever the verdict (`--json`: `closes_not_counted`, `max_total_cost_with_closes`). Give the files the short it closes (an `OPENING` line with a negative quantity will do) or correct the code, then `tjs run`.
  - **FILING REQUIRED can become NOT SETTLED** where only foreign cash of unknown cost took the total over the threshold (TJ-6521): `filing_required` is `null` there. It is never "no T1135 required": give the deposit its cost (`tjs fx-cash --ledger v2` names it) for a verdict.
  - **The maximum moves either way** where foreign cash was between two of your accounts across December 31 as the currency's average cost changed, or on any day with `tax_date = "trade"` (TJ-6506, TJ-1129).
  - **Rows move, the maximum does not:** one row in place of two after a ticker change (TJ-6511), two in place of one after a merger into shares already held (TJ-6512), so the per-country maximum (a sum of the rows') can rise; no row for a position held only short or not held in the year (TJ-6514, TJ-6515, TJ-6516), whose income or gain leaves the per-country totals and is named.
- **Spin-offs and mergers (Canada).** Run `tjs run`, and `tjs check-filed` for a filed year.
  - One s.86.1 election over a CAD and a USD holding of the parent moved its amount once for each (TJ-6478). It moves once now: the parent's cost rises back, and the new shares' falls, by the amount counted twice. If you had entered half of it to make up for that, enter the whole: `tjs elections <account> --set <event>=rollover_s_86_1 --hint allocated_acb_cad=<amount>`. A US §355 election's `allocated_acb` over two holdings of the parent is shared the same way: enter the whole there too.
  - A parent sold in whole at a loss before an s.86.1 spin-off: no figure moves, but if you wrote the `.tt` ADJUST the warning asked for, the amount is counted twice. docs/troubleshooting.md has the correction by hand ("cannot move the reduction to that sale").
  - A Questrade or RBC spin-off whose cash in lieu was taken back and paid in the other currency (TJ-6429, TJ-6430): the fraction's proceeds move to the payment that stands.
  - The same number of shares at Questrade and at RBC in one taxjson account: a spin-off gives the new shares, the deemed dividend and the cost moved for both holdings now, not for one. Take out every `.tt` line that added the second by hand, which now counts it twice: its BUYSELL of the new shares, and its ADJUST lines of the parent's cost and the new shares' (`BUYSELL 2026-06-15 10:00:00 ZYR.TO 4 CAD 0 0 0`, `ADJUST 2026-06-15 10:00:00 ZYQ.TO CAD -45.00`, `ADJUST 2026-06-15 10:00:01 ZYR.TO CAD 45.00`). `tjs run` names the ones it finds ("Duplicates: .tt lines may count a holding twice"). Then check that the amount saved (`allocated_acb_cad`) is the one for a single holding: it is moved at each broker. A note in `reports/<account>.sum` names the day ("has the same rows at two brokers"). The same goes for two accounts at one broker, one's cash in lieu paid in CAD and the other's in USD ("in two broker accounts"), but for the amount: it is moved once for the two, so check that it is the one for both.
  - An RBC merger held in two accounts of one taxjson account (TJ-6430): where one's cash in lieu was taken back and the other's paid in another currency, one ratio is applied, not two ("conflicting splits"), so the new shares held and the fraction sold change; where one's was paid in two currencies, no sale is made, and an UNBOOKED line names the cash.
  - Two RBC accounts in one taxjson account, one stating a spin-off's fraction and one not: the sale has its own cash only, and the other cash is an UNBOOKED line to book by hand.
  - A registered account's spin-off with cash for a fraction (TJ-6482): a loss on the same shares in its 30 days can have more denied, by the fraction, where the cash came after day 30.
  - **Questrade: a share exchange (`MGR` rows) now stops a taxable account's run for an election** (exit 3), where the run left its rows UNBOOKED and ended well (TJ-6644). `tjs elections --pending` shows the event and its choices, `tjs elections ACCOUNT --set EVENT=ELECTION` makes one; then `tjs run`: the old shares leave the books, the new ones have a cost, and sales of them have a gain (none before: they were short sales), in a filed year too. A registered account's shares move with their cost, unasked. If you booked the exchange by hand: `.tt` lines keyed `row=<key>` to its rows keep booking it, it is not asked about, and no figure moves; to have taxjson book it instead, delete them. A line with no key that moves the old ticker to the new (a `SPLIT` with the exchange's ratio, or a `RENAME` of a 1:1 exchange; a `RENAME` in ticker.map or another account's `.tt` file too) is counted once under `rollover_s_85_1_5`, and is best deleted; under `taxable_disposition` it stops the run until it is, for any broker's merger (the exchange was booked twice), unless the account held none of the old ticker on its day, it says `late=fold`, or it is a `RENAME` and the shares held that day are not known (a Questrade exchange then stays UNBOOKED; for another broker's, "1 trade(s) in … after its rename" is said: `late=fold` or `late=separate` on the line answers it). Beside any other line that may have its shares in the books (one that adds shares of the new ticker, an `OPENING` too; a sale of the old from 50 days before; a `SPLIT` of one ticker beside a `RENAME`, or a `RENAME` alone where the exchange has a ratio; a `RENAME` of the old ticker to a third one near it, or through a third one to the new; a later `RENAME`, or one with `late=fold`, beside a taxed exchange while old shares are kept; any of these, or a `SPLIT` of the old ticker to the new, in another taxable account's `.tt` file or in a CSV read by a column mapping; an export's sale of just the shares exchanged and purchase of just those received, in any lots, within 50 days of it) the exchange is not booked: its rows stay UNBOOKED, as before, and name each. Delete those you entered for it where the message says so; to keep your own figures, or where one is another trade, book each UNBOOKED row by a line that ends with its `row=` key, in place of those you entered for it. An undated ticker.map line that makes the two tickers one, or a `RENAME` with `late=fold`, leaves them UNBOOKED too, beside every taxed exchange (a loss would be denied), where the ratio is not 1, and where new shares were held before or old ones are kept (one cost for both): remove it. Its rows stay UNBOOKED too where the cost is carried, unasked in a registered account, and the account (or, for a taxable one, another taxable account) keeps old shares, or may (a split you entered, a transfer of the old ticker, or an earlier exchange into it: how many are held is then not counted), or the old ticker was traded that day: book it by hand, as the Warning says. And where the election taxes it at no value (0 entered, or IB's export in the account has the exchange too, whose election asks for none): set the value by the command the Warning gives.
  - An RBC merger under `rollover_s_85_1_5` whose export states no ratio (TJ-6483): the sale of whole shares it made up, and its loss, are gone. Where no row states the fraction either, the run now stops and asks for `new_per_old`, the new shares per old share in the merger's terms. A registered account is not asked: it holds the shares delivered.
- **A new question about `[carryover] claimed` (Canada).** A project with a `claimed` amount under one of the 3 years before it, no lock of that year or an earlier one, and a loss of its own is asked whether a loss from before the files met the claim, or this year's T1A does. Add the line the message gives: `carried_back = { 2025 = 0, earlier = { 2024 = 300.00 } }` where losses from before 2024 met the claim, or the one with the amount this year's T1A carries back; `earlier` is what 2024's return, as first filed, applied, with no T1A's part in it. A year with a gain carries nothing back to such a claim. A year closed before with a `carried_back` in its lock that no T1A made carries too little forward. Start with the oldest such year: answer in its project, `tjs run`, close it again (`tjs close-year --force`), then `tjs run` and close each year after it again, in order: they read the answer from its lock. No `tjs unclose-year` is needed.
- **`[carryover] claimed` for the project year is what is applied.** An entry below the most the gain allows now moves the estimate, the minimum tax and the lock, which applied the most. Compare a closed year's `applied` with its return.
- **A year between the last lock and this one stops the close (Canada).** Where the net capital loss carried in comes from an older lock than last year's, and this project's sales or `[carryover] claimed` entry of a year since show it can have used or added to the balance (and do not leave it as it was), `tjs estimate` gives no carry-forward and `tjs close-year` stops (TJ-6610). If that year's return applied none of the balance, add `2023 = 0` to `[carryover] claimed`; if its T1A carried its whole loss back, add `carried_back = { 2023 = 30.00 }`, with the amount in `claimed` under the year it went to; or type the balance carried into this year in `[estimate] other_losses`. Otherwise close the years named in their own projects, the oldest first, each with what its T1A carried back in the earlier years' `claimed` amounts and, where it carried a loss back, its own `carried_back` entry with `earlier`. All are 100% amounts: line 25300, the T1A and the notice of assessment show half, so type twice that. A year already closed on an older lock can carry forward a loss a year between had used: `tjs estimate` in its project names the year between where the sales or claims show one; either way compare its `opening` with your notice of assessment (twice the net capital loss it states) and, where it differs, type the balance and close it again (`tjs close-year --force`), then each year after it.
- **A question about a year with nothing here (Canada).** Where a closed year's `[carryover] claimed` amount is above what its lock applied and a year since is from before the project's first sale and has no lock in it, its T1A may have made the rest: add `carried_back = { 2023 = AMOUNT }`, twice what the T1A shows, 0 if it sent none (TJ-6611). Not where the project has rows of that year and no taxable sale: it is read as sending none, and said. A year closed before on this fault is asked too: add the line in its project and close it again (`tjs close-year --force`), then each year after it.
- `tjs carryover --json` can have `opening_gap`, `opening_since`, `claims_read_whole`, `years_read_empty`, `carry_back_kept`, `earlier_from_lock` and `carry_back_cant_tell.absent`.
- `tjs estimate --json` adds `losses_applied_from`, `losses_applicable` and `claims_met` (who met how much of each claim); a lock can have `claims_met` and `applied_source`; `tjs carryover --json` can have `claims_met`, `claims_met_elsewhere`, `claims_grown` and `carry_back_cant_tell.before_books`.

### v5.1.0

`tjs sanity` and `tjs opening` read a holdings file or positions report with ticker.map's `GLOBAL` and `DISTINCT` case pairs (TJ-5073). In a project with a `DISTINCT` line whose symbols differ only in letter case, `tjs sanity` no longer lists the class as missing and the other as off by its quantity; an `opening_<date>.tt` an older `tjs opening` wrote from such a file holds the class's shares under the upper-case symbol: write it again with `tjs opening <account> <file> --force`, then `tjs run` (a later sale's cost and gain move: 66.67 and 58.33 become 100 and 25 in the example of the troubleshooting entry). A report that spells one symbol two ways with no line saying which is now refused (exit 2), and `tjs opening` refuses a ticker.map that is not UTF-8.

`tjs run` now stops at the corporate actions (`taxjson-corp-actions` exits 2) where two saved elections that make different choices could apply to one event, because a ticker.map `DISTINCT` line that kept two spellings apart, or one security's exports, was removed (TJ-4622). Say the event's election with the `tjs elections <account> --set` line the message gives; the merger's figures then follow that election (an older release used the other security's).

In Canada, a trade executed on a split's day and settling after it is taken through the split at its own account's copy's clock time, the earliest where its books hold two (TJ-6082). v5.0.0 read the kept copy's time (the first taxable account's by name) for every account's trades, in the engine and, since TJ-6061, in the count, `tjs list --date`, `tjs roc` and each account's share of the pool. Where two taxable accounts' copies of one split are stamped at two times on one day and an account trades between the two that day, settling later, the pool's shares, the costs in the pass across accounts and the gains after it can move: TJ-6061's books (cash's copy 00:00, margin's 20:25, margin's 6 bought at 09:30 settling two days later) hold 60 where they held 54, margin's cost 156.33 becomes 169.20 and cash's 125.07 becomes 112.80 (the pool's 281.40 becomes 282.00), margin's `[[distributions]]` count "30 sh x 0.1/sh", 3.00, becomes "36 sh x 0.1/sh", 3.60 (`tjs list --date`'s 30 becomes 36, `tjs roc`'s ADJUST 3.00 becomes 3.60), and the run's ATTENTION line for these books goes. With a third account holding no copy and trading that day too, margin's count moves from 30 to 36 (3.00 to 3.60) and the pool's cost from 440.40 to 441.00; the account with no copy reads the kept copy's time (the first taxable account's by name) in every count of its shares, whatever the order of the accounts' tables, and the run says so, naming the `.tt` line that decides it. The views of an account with no row of a merger at two ratios read the kept row too, in either order of the tables (12 shares, 116.25 at cash's 1, where margin's table first gave 12.6, 122.06 and "0.6 MORE than the pool"; with the kept row margin's, 12.6 where the views said 12 and "0.6 short"); of one split stamped one day at two ratios, such an account is lent the kept copy's (24 where 36 was read); no filed figure moves, and `tjs sanity` can stop reporting a QTY_MISMATCH for that account. A registered or affiliated account's trade of that day reads its own copy too, which can move a superficial loss beside it: 6 units and 6.00 denied (a gain of -34.00) become 3 and 3.00 (-37.00). A sale after the split moves its gain by the cost's change, so a closed year can read `filed <year> DRIFTED vs <year>.json` on the next `tjs run`, and `tjs check-filed` exits 1: check the drift, then amend the return or re-close the year (`tjs close-year --force` in its project). A Canadian gains file's `split_dates` (work/.blend_gains_wash.json) names a copy only where an account's own walk would read it at another time than the engine: a copy of an account whose books hold two copies of the day at two times, at its earliest copy's time, where its trade executed between them settles after the day (v5.0.0 named the kept copy's date and time for any taxable trade executed between the two times). Books whose copies agree, or with no trade between the two times, do not move.

In Canada, a registered or affiliated account's own later row of a merger or a ticker change dates its own exchange where its own rows trade the old ticker between the event's earliest row and its own row's day (TJ-6099). A loss whose window holds that account's trades can move its denied amount and the part lost for good: margin's loss of 500.00 beside the RRSP's purchase of 2 between the two rows, 260.00 denied with 50.00 for good, becomes 270.00 and 60.00 (273.00 and 63.00 where every row gives 1.05: 262.50 and 52.50 before); with no row electing an exchange, a loss on the old shares beside such a purchase, none denied, now denies it through the account's own ratio (10.00 for 2 bought at a ratio of 2 or 0.5, 30.00 for 6 at 3). A loss on the old shares beside that account's purchase of them on the event's day, denied for good, is no longer denied where the account's own later row elects the exchange by day 30 (20.00 becomes none; TJ-6375). A trade on the account's own row's day stays after its exchange, said as before. A trade executed between the two rows and settling after the account's own row's day now stops the run, as in a taxable book, naming the trade and the row (it was read as a late row, said): correct the trade's settlement date or the row's date to the account's statement, then `tjs run`. Nothing moves where no trade falls between, nor where another rename or merger of either ticker is within 61 days, or a split of either from the event's day on (TJ-6375); but where only the account's own row elects the exchange, its purchase of the old ticker on the event's day no longer counts as the new ticker's (a denial of 30.00 becomes 18.00).

In Canada, a registered or affiliated account that held a merger's old shares, with no row of a merger whose accounts' rows give different ratios, now stops the run where the shares it received decide a filed figure (TJ-6030): `taxjson-gains` exits 2 and `tjs run` stops at the gains with an error naming the account, the loss and the first figure that differs at the lowest and the highest ratio (a denied amount, units, the part lost for good or a gain), and the `.tt` SPLIT line to add (books that computed before, at the pool's ratio, with such a loss: 12.48 units, 7.68 lost for good, in the RRSP's case). Add the line at the ratio the account's statement gives, then `tjs run`. Books where every filed figure is the same at both ratios compute as before.

An `ALLOWLOSS` line may give its sale's settlement date beside the trade date, `settled=<date>` (TJ-6063). Lines you wrote read as before. When the run stops on a line that names two or more denied sales, the line it gives for each is now its trade date, with `settled=` where that date names another denied sale of the same units (v5.0.0 could give the settlement date alone, which still works). A sale v5.0.0 said no line names, there or for the total units of sales that settle apart, now has one: with that line, `tjs run` allows its loss, so the gain moves by its denied amount and the replacement's ACB is not raised by it (in the TJ-6063 shapes, 100.00 per sale of 50 units). One day's sell-down that a purchase splits into two sales of the same dates and units still has none.

In a US project, an `ALLOWLOSS` line is read by its trade day's sell-down in the account, whatever day each fill settles, as before v5.0.0 (TJ-6045). A line dated the trade date with the whole sale's units, or without units, applies to every fill of the sale: each fill's loss is claimed, nothing is disallowed and no basis is added to the replacement (fills settling 02-07, 02-10 and 02-07: 450.00 claimed where the run stopped).

A line written for v5.0.0 and dated a fill's settlement date, or giving one fill's units, may now name the whole sale, another sale or none. Check each US `ALLOWLOSS` line against `tjs sum`'s filing positions (FILING POSITIONS; `filing_positions` in `--json`): the trade date, units and loss of the sale it names. A line that names none stops the run, naming the sale's own line (its trade date and units). A line that names another sale, or the whole sell-down, runs without a word: where it names another sale, the loss claimed is that sale's; where it now names the whole sell-down, `filing_positions[].qty` and `.loss` grow to the whole sale's, and the sale's other fills carry the position's note (where such a line has no units, v5.0.0 applied it to that sell-down's only denied fills: its gain rows, and the denial the rule would make, are as before). Write the line of the sale you claim, then `tjs run`.

A fill under the walk's units (1e-8) inside a sell-down is in no sale and splits none, so a line that named such a sale names it as before. No other US figure moves.

`[settings] leaps_months` is no longer counted among what the books are built from (TJ-4983). In a year closed while taxjson.toml set it, `tjs check-filed` and `tjs run` now note "1 frozen input(s) changed since the year was closed: taxjson.toml" (the figures still match): the lock recorded the setting with the run's settings. Check that nothing else in the file changed, then `tjs close-year --force` there to record the current file, or leave the note.

Interactive Brokers: a corporate action's delivered fraction is kept, at its whole value, unless a journal of the shares says it is the broker's rounding residue (TJ-5537). A merger, exchange or spin-off that delivered 100.005 shares now books 100.005 at 200.01 where it booked 100 at 200.00: the new shares' count and cost move by the fraction, and so do a later sale's cost and proceeds (a sale of the 100.005: 300.01 on 200.01, where 100 sold for 300.00 on 200.00 and the 0.005 was left at an unknown cost, for reporting by hand), and the year-end holdings, T1135 cost included. A spin-off's (s.86.1) or a US reorganization's new shares take the whole allocated cost (210.00 where 209.92). Where IB's cross-listing journal moved fewer shares on than the merger delivered, in its statement or a later one, nothing changes. A fraction under 0.01 with no such journal is said once in `reports/<account>.sum`; if the broker holds the whole shares only, the statement with its cash-in-lieu row books the fraction's sale (docs/troubleshooting.md). Run `tjs run`.

`tjs slip-audit --import-cra` no longer adds an amended slip placed under a broker account beside a slips.toml table of no broker account of the same issuer, account and currency (TJ-1353): it lists it, and leaves slips.toml unchanged. Where an older release added it, delete the table it amends (the audit counted both).

With crypto exports, `tjs cash`, `tjs fx-cash --ledger v2` and `tjs t1135` (and `tjs sum` with `fx_cash_ledger = "v2"`) now exit 2 (`tjs run` an ATTENTION, `--strict` exit 1) where one broker's id is one kind of cash event in one export and another in a second (TJ-5225), or where an export with no ID column and one with IDs whose times meet each hold a row of one day, kind, currency and direction the other lacks, with another amount or description (TJ-5226). Both were booked before. Delete the wrong copy's row, as the message says; the cash figures of an account that had such a pair move to the one copy's. Run `tjs run` once after upgrading: the run's cash sidecar now keeps each export's first and last row time, and until it does the second refusal asks for that run.

Canada: a sheltered account's basis left on an empty pool now leaves `tjs sum --json`'s `readiness.complete` true, with an advisory `{"kind": "stranded-basis", "detail", "fix"}` (TJ-6239); `tjs form-export` read it so already. A script that reads `advisories` by `kind` meets a new kind. No figure moves.

In Canada, a purchase under a renamed ticker on the rename's day after the rename no longer counts among the new ticker's older units in a superficial loss (TJ-3301): a denied amount it raised falls (80.00 where it was 100.00 in the item's book, and a later loss's 52.00 where 60.00), and the replacement's cost with it.

In Canada, `tjs run` may now give a new Warning, `Assignment delivery: <underlying> in <account>: ... booked, ... the other way.`, where reading an option assignment's delivery as every trade of its account at its strike from 3 days before to 7 days after gives another figure than the books (TJ-3223). No figure moves, nothing is refused and `tjs run --strict` does not stop on it. A script that reads `readiness.advisories` by `kind` meets a new kind, `assignment-reading` (`tjs sum --json`, `tjs estimate --json`, `tjs form-export --json`, `tjs gains-cra --json`), and `reports/run_summary.json` `parser_warnings` can hold its line; a project whose closing block was empty can now show it, and one whose block held only the holdings items now names step 5 of docs/getting-started.md in its heading in place of step 6. Where this Warning is the run's only message shown by its headline, the block's last line is "Info: Then `tjs checklist --run` (the next step); each message's detail: `tjs run --details`" in place of "Info: Then run `tjs checklist --run`: it checks every step and names the next one.", as after any message shown by its headline. On a terminal the block names the check's underlyings only where they fold none of its other lines: else one line counts them ("Assignment delivery: 3 underlyings give other figures read the other way — `tjs run --details`"), else the block leaves the check out; the pass shows each line's headline as it runs, cut at the terminal's width, and the whole line is in `tjs run --details`, the pass's `.diag` and `reports/<account>_wash.sum` (`tjs sum` says it too). In a project whose year is before an assignment's, `reports/<account>_wash.sum` can show the line under its heading "-- notes about events after <year> (they do not affect the <year> figures; act on them in that year's project):". The pass across the taxable accounts takes longer, its books walked once more (twice where the check gives a Warning): on made-up books of 1,500 to 3,700 rows with up to 800 option assignments, 2.4 to 3.7 times as long, and about twice the memory at its peak (about 200 MB).

Canada: a superficial loss whose call series can be read another way than the books read it now gets a Warning in `tjs run`, `tjs sum` and `tjs estimate` (TJ-6246, TJ-6298); `tjs amt --details` and `tjs amt --json` pass on the estimate's line. The DIAGNOSTICS of `reports/<account>_wash.sum` and `reports/run_summary.json` `parser_warnings` can hold the Warning. `tjs sum --json`, `tjs estimate --json` and `tjs form-export --json` carry one advisory `{"kind": "call-series-reading", "detail", "fix"}` per loss (or one, its fix ending "report it", where the check could not run), and `readiness.complete` stays as it was. A script that reads `advisories` by `kind` meets a new kind; schema_version stays. The end of `tjs run` gives the losses one line ("Warning: [margin] Call series: 2 superficial losses read another way — `tjs sum --details`"); where the list's other lines fill it, that line gives way to them. Where the run says one, the list's heading ("Before you trust these numbers") names step 5 of `docs/getting-started.md` where it named step 6 before (step 6 is for a list of only the holdings lines). The end of `tjs run` changes in two more ways where the Warning is said. A run whose closing block was absent, or held only its closing line, now shows the heading, the call-series line and the closing line. And where the Warning is the run's only shortened message, the closing line is the one for a run that shortened a message: "Info: Then `tjs checklist --run` (the next step); each message's detail: `tjs run --details`" in place of "Info: Then run `tjs checklist --run`: it checks every step and names the next one." No figure moves. Settle each one as its lines say (`docs/troubleshooting.md`).

`tjs run` may say a new Warning about a Questrade split row (TJ-5947, TJ-6344): `Warning: [<account>] Split: ...` in its closing block for a taxable account, after the block's own lines and the call series and assignment checks' lines, before the line of splits booked on one of two readings (counted in one line, `Split: N splits to check`, where the block has no room for their headlines or a headline is wider than the terminal, and none is shown where it has no room for that line). `tjs sum` may add a `! N splits to check against the broker's statement` line, and `tjs sum --json` and `tjs form-export --json` a `readiness.advisories` entry of kind `questrade-split-reading`. No figure, refusal, exit code or line of the closing block moves (the block's heading included).

Two new files may appear in work/ for an account whose Questrade export holds split rows the parse books, and `tjs clean` removes both. `<account>_questrade_split_evidence.state` is written beside its Questrade parse, even where every row fits its booking; it has its own record in work/.deps/, and the account's base merge's record names it as an input, so a change to it rebuilds the books (the same books). `<account>_split_findings.state` is written beside the account's books where the check found something; it has its own record too. A run that parses an account's Questrade export with no split row it books leaves neither for it, and its records are as before. After the account's Questrade export is removed, an evidence file and its record from an earlier run stay in work/, as the account's `<account>_questrade.cash` does, until `tjs clean` (or the account's next Questrade parse) removes them; nothing reads them. Where an account with the check's files leaves the project, the run's note on the files the last run built and this one does not counts them too (`removed 31 files` where it said 29).

Canada and US: `tjs run` can say a new Warning, "ZZQ.TO: split rows of ...: booked as 2 splits, may be 1", where split rows the books count as several splits may be one (TJ-6145). No figure moves, nothing is refused and `tjs run --strict` does not stop on it. Check the broker's statements as it says (docs/troubleshooting.md, "booked as 2 splits, may be 1"); no line to write is offered. On a terminal the closing block adds one line for it ("Warning: splits of 1 security booked on one of two readings (ZZQ.TO) — tjs run --details"), after the other three checks' lines (call series, assignment delivery, Questrade split rows) and the first of the block's lines to go: only where that line fits on one line and the block stays within six lines; a project whose closing block was empty can now show it. `readiness.advisories` of `tjs sum --json`, `tjs estimate --json` and `tjs form-export --json` gain two kinds: `split-reading` (`{"kind", "rule", "symbol", "detail", "fix", "on", "taxable", "compared", "booked", "other"}`, or `{"kind", "detail", "fix"}` where the check could not run) and `pool-gap` (`{"kind", "symbol", "detail", "fix"}`, TJ-6124). `complete` is unchanged for them. A script that reads `advisories` by `kind` meets new kinds. Where there is something to say, reports/run_summary.json gains `split_readings`: `[{"symbol", "text"}]` (null where the check could not run), and the run writes work/split_readings.state, which `tjs clean` removes; a project with nothing to say gains neither. A file of your own at work/split_readings.state is removed by a full run (backlog TJ-6353): keep your files out of work/.

### v5.0.0

Canada: `tjs estimate` reads a TAX row in the year the books count its payment's income in (TJ-6182). A Canadian trust's distribution of a December record date paid in January: its tax moves from the pay year's estimate to the record year's; the estimate's foreign tax, its 15% cap and its tax (and `tjs sum`'s, `tjs amt`'s, `tjs instalments`' and `tjs plot-tax`'s that read it) can move in both years. Run `tjs run`, then the estimate of each year again.

A `.sum`'s INCOME SUMMARY counts each dividend and payment in lieu at its gains file's figure (TJ-6138): its GROSS DIV, PIL, NET INCOME, SUBTOTAL and TOTAL NET INCOME can move by up to a cent a row where a converted dividend lies near a half cent, to the figure of the ticker table above it, `tjs sum` and the year's lock. `work/<account>_report.json`'s `income` `ticker_stats` give those figures (four places). No filing figure moves.

US: a project whose books leave a basis adjustment unapplied ("unapplied basis adjustment: … the row was NOT applied") in the pass filed (the gains pass across accounts where it ran, else the account's own pass) now reads not ready (TJ-6125): `tjs sum` says "1 conservation problem in the books", `tjs sum --json`'s and `tjs form-export --json`'s `readiness.complete` is false with the issue in `issues`, `tjs form-export` prints the form (exit 0) with a `! ` line saying it, and the checklist's form-export step asks for the issue's fix, where all read ready. Re-date the row before the sale, or report the sale's adjustment by hand (docs/troubleshooting.md: "was NOT applied (an unapplied basis adjustment)"), then `tjs run`. A sheltered account's row, and a row only an account's own pass leaves unapplied that the pass across accounts, the one filed, applies, move no filing figure: `readiness.advisories` gains `{"kind": "unapplied-adjustment", "detail", "fix"}` (in `tjs sum --json` and `tjs estimate --json`; `tjs form-export --json` carries the own-pass kind only, as it reads the taxable accounts), `complete` unchanged; a script that reads `advisories` by `kind` meets a new kind. No figure moves.

`tjs form-export` says in its text each problem its `--json` reads not complete on (a conservation problem, an option assignment's premium in no gain, a dividend compensation on a short not settled), as `tjs sum` does: a `! ` line each, where the form was printed with no word (not `--form txf`, which writes its file without them). `tjs form-export --json` is unchanged.

RBC Direct: a dividend booked at an assumed 15% withholding is said in the views that did not say it yet (TJ-6179, TJ-6180, TJ-6181, TJ-6228). Two figures of `tjs div-estimate` move (it reads only the books, so a re-run of `tjs div-estimate` shows them; nothing is filed from it):
- a payer whose history it reads only from such payments projects its withholding at 15% exactly, where it read the ratio of the rounded figures (0.150021): its projected withholding can move by a cent;
- a payer whose history holds a reversal and the payment it reverses leaves both out, as every income view does: its rate, its last payment a share and its projection are read from the payments left, where the day's legs were netted (a payment reversed and paid again the same day read 0.1213 a share for a payment of 1.0625, and a withholding rate of neither payment: 58.8% for one a WITHHOLD line gives at 20%).

For `--json` readers, every key is added (schema_version stays):
- `tjs div-estimate --json`: each row's `withholding_rate_assumed` (true when the rate is read from a payment whose gross and tax were inferred) and `assumed_withholding` (the pay dates of the history's payments so inferred; `[]` when none);
- `tjs plot-tax --json`: each month's row's `assumed_withholding` (`[{"account", "symbol", "date", "action", "income"}]`, the gains files' entries the month table counts in the month; `[]` when none) and `year_assumed_withholding` (the entries it counts in no month of the year, in the YEAR line only: a trust's distribution of a December record date paid in January; `[]` when none);
- `tjs amt --json`: `assumed_withholding` (the estimate's readiness advisories of that kind, a line per account; `[]` when none);
- `tjs sum --json` and `tjs estimate --json`: `assumed_withholding_sheltered` (the sheltered accounts' payments the totals of all accounts add, `[{"account", "action", "date", "income", "symbol"}]`; `[]` when none); `tjs divs-sum --json` and `tjs dil-sum --json`: `assumed_withholding_sheltered` (the shape of the view's own `assumed_withholding`; `[]` when none); `readiness` does not read them;
- `taxjson-sum-income --json`: `assumed_withholding` (the `tjs divs-sum --json` shape); `taxjson-sum-gains --json`: `assumed_withholding` (the gains entries' shape, `account` the `--account` given or ""); `work/<account>_report.json`: both, in `income` and in `gains`;
- `tjs years --json`: each year's `totals.assumed_withholding`, the lock's record: `[]` for none, `null` for a lock closed before the record (every lock an earlier taxjson wrote: unknown, never "none"; `tjs close-year` again records it); a record that is not a list of such entries is the lock's damage, the year's `problem` naming the reason, and `tjs check-filed` says it;
- `tjs t1135 --json`: a property's `assumed_withholding` is false where its only such payment and its reversal cancel.

`tjs close-year` writes `assumed_withholding` in every lock (`[]` for none).

A gains file whose dividend row has no `dividend` (or payment in lieu no `pil`), missing or null, stops `taxjson-sum-income --gains` with one line naming the row (exit 2), where it was read as 0.00; inside `tjs run` the account's `work/<account>_report.json` is not written and the run warns "could not write <account>_report.json: …" with that line, and goes on. A file the run wrote always has the figure; run `tjs run` again (TJ-6138).

`tjs clean` stops where it removed (TJ-4973): a file a stage of `tjs run` writes in `work/` or `reports/` (a book, a report) goes only when the record the run keeps of it in `work/.deps/` holds its bytes; when any such file was changed since the run, has no record, is a link, a folder, a pipe or cannot be read, `tjs clean` removes nothing, names each file and why, and exits 2. So does anything in `work/.deps/` that is not one of the run's records (a file of yours, a `.tt` file, a `.bump` an older taxjson left). After a run stopped by Ctrl-C, for elections or under `--strict`, only `work/to_base.csv` is named (TJ-6188); after a run killed (`kill`, a power cut), a file it was writing may be named too: finish a `tjs run` online, then `tjs clean`; any other file: move or save it outside `work/` and `reports/`, then `tjs clean` again. A file saved over by hand while `tjs run` runs is one changed since the run (TJ-6209): `tjs clean` names it, and the filing commands refuse the gains book of an account with no wash pass saved over that way, until a run writes it anew. A conversion of an input name of 222 letters or more has no record: `tjs clean` names it after every run until you move it out. A project an older taxjson ran has no records: `tjs run` writes the records of what it builds; a view built on demand (`work/<account>_gains_all.json`) is built again, with its record, by its command (`tjs winners all`). From a year folder it reads the settings of the year folders beside it too, and stops when one names a file it would remove; from anywhere, a setting naming a file of the export it would remove stops it; a folder holding the years that cannot be listed, a year folder that is a link or cannot be looked into (the folder holding the years skipped such a year), and a year folder reached through a link stop it as well. `tjs clean --json` (schema_version stays) and `tjs clean --dry-run` refuse the same way: the `Error:` on stderr, nothing on stdout, exit 2; a script that reads the `--json` document finds none. A completed `tjs run`'s files all go, as before. A setting that names no path it can check (a date or a number among an account's `holdings` files, a NUL in a path) and a `taxjson.toml` that is no regular file stop it too, with one line naming the key. `tjs run` is unchanged: `work/.deps/` stays taxjson's records' folder (keep nothing of yours in it: `tjs clean` names what is not a record). No figure moves. `tjs clean`'s refusal reads differently: "cannot show that N files are as `tjs run` wrote them: nothing was removed", then a `path:  why` line per file (each was `- path: why`; one too long for a line: its path, then its why), then one line on what to do; a script that read those lines reads the new ones.

`tjs clean` removes every file of `work/` and `reports/` it names as taxjson's only while its record holds its bytes, a stage's or not, and an export's copy or the comparison's copy of the reports only by the hashes their records hold (TJ-6186). Before the first `tjs run` of this release it refuses what an older taxjson wrote with no record of its bytes (exit 2, nothing removed): the checklist's verdicts, the record of what the books were built from, the stamps, a stage's notes and the export's copies ("no record says `tjs run` wrote it"), and `work/compare/prev/` ("no record of the copies `tjs run` made there"). Run `tjs run` first: it notes every file it writes or finds unchanged, writes the export's record with each copy's hash and takes the comparison's copy again. A file another command writes (`tjs checklist --run`'s verdicts) is noted when that command writes it again; until then `tjs clean` names it: run the command, or move the file out. A temporary file, an older taxjson's file in `work/` (`.code_fingerprint`, `.wash_inputs.json` ...) and a retired watchlist in `reports/exports/` are no longer removed by `tjs clean`: it leaves them and names them in one line; delete them yourself.

The exports folder (`exports_dir`): the export's record an older taxjson wrote holds no hashes (TJ-6193), so no record shows whether a copy was edited since. The first `tjs run` of this release moves to `work/kept/` every copy that record lists and that does not hold the bytes this run writes there (the holdings and the radar, which carry the time they were made, and any copy you edited; the README and the radar's report stay), from an exports folder on another file system too, and says so in one line ("moved 3 copies an older taxjson's export wrote in ../exports/ to work/kept/ (its record holds no hash, so an edit since cannot be told): ../exports/margin_holdings.toml, ...; this run's are written in their place"; `tjs run --details`: where each went), then writes its own: delete those in `work/kept/` unless one held an edit of yours. Until that run, `tjs clean` refuses the copies ("no record says `tjs run` wrote it"). A folder at a copy's name is kept and named; the export no longer fails on it.

A run moves to `work/kept/`, and names, what it removed before with no record to show taxjson wrote it (TJ-6194): on the first run of this release that writes its list, an older taxjson's files (`work/.deps/*.bump`, `.wash_inputs.json`, `.missing_history_applied`, `.phantoms_applied`, `.project_maps_applied`, `.code_fingerprint`); the watchlists a run before v0.20 left in `reports/exports/` (`*_SA.csv`, `*_FG.csv`, `*_TV.txt`); `reports/fx_cash.rpt` the run does not write, and `reports/run_summary.json` it writes again, when no record vouches for them (the summary an older taxjson wrote is replaced by the first run of this release, as it was: nothing moved; after a first run that was `tjs run --account` or that stopped, Ctrl-C, for elections or under `--strict`, the next run moves it to `work/kept/` and says so, as it does one in a `work/` with no records); a parse's transfer evidence and notes, and the notes beside an account's books, with no record of their own, when the export or the account leaves. So does `tjs run` with a `work/to_base.csv` that no record of taxjson's holds (a file of yours, one copied in, a project v0.41.0 or older ran, a `work/.deps/` removed or damaged, the run's own file edited since, a link) before it writes the rates anew (TJ-6212), where it wrote over it; until that run, the filing commands read a link at that name as no file the last run wrote (exit 1, kind `rates-changed`, where they read the record through the link). taxjson deletes nothing in `work/kept/`: delete what you do not need. A file at `work/.code_fingerprint` after that first run is no longer deleted by every run: the run leaves it, as `tjs clean` does.

`tjs init` writes `[accounts.crypto]` commented out (TJ-6230). In a project with no crypto account, `tjs format` now adds those three commented lines below the note on more accounts, so `tjs format --check` and the checklist's format step say taxjson.toml is not laid out: `tjs format --write` once. A project whose crypto account `tjs init` wrote live and that holds no exchange export is refused by every filing command, as before (TJ-6002): delete the table.

RBC Direct: a dividend row marked `NON-RES TAX WITHHELD` (the export gives only the net) is now said to be booked at an assumed 15% withholding, by `tjs run` and by the filing reports that show its figure (TJ-5548). No figure moves. Only a statement that gives each payment's gross and tax confirms the rate; in Canada `tjs slip-audit` checks the year's totals, in the US compare them with Form 1099-DIV or Form 1042-S. taxjson has no way yet to book the real figures. For `--json` readers, every key below is added (schema_version stays):
- both countries: the books' DIVIDEND, DIVIDEND_IN_LIEU and TAX rows of such a payment carry `withholding_basis = "assumed"` (the key is absent on other rows), and so do the same rows of `tjs divs --json`, `tjs dil --json` and `tjs events --json` and the gains files' income entries;
- both countries: the `readiness` of `tjs sum --json` and of `tjs estimate --json` carries `advisories` only when there is one: `[{"kind": "assumed-withholding", "detail", "fix"}]`, one per account, the `fix` the country's (Canada's names `tjs slip-audit`, the US's Form 1099-DIV or Form 1042-S); `complete` does not change for it (a complete readiness says every row is in a total, not that the inputs or the foreign tax are right);
- Canada only, the `estimate` block of `tjs estimate --json` and of `tjs sum --json` (when an estimate is requested, for example with `--other-income 50000 --province ON`): `foreign_tax_rows_inferred` (always; true when the tax counted from the TAX rows draws on rows inferred from a net, per security and account, after the 15% caps, at calculation precision, an inferred reversal that lowers the count included) and `foreign_withholding_inferred` (always; true when any TAX row read for the year was inferred, counted or not); when one was read, `ftc_source` no longer says "actual", says whether any of the tax counted is inferred, and `notes` gains one giving their net. The US estimate has neither key;
- `tjs divs-sum --json` and `tjs dil-sum --json`: `assumed_withholding` (always; `[]` when none), the taxable payments whose dividend the view shows, each `{"account", "symbol", "date" (paid), "income_date", "tax_date", "currency" (the payment's own), "net", "gross", "tax" (as the parser booked them), "rate" (0.15), "source" (the export)}`;
- `tjs slip-audit --json`: `assumed_withholding` (new; `[]` when none), the year's payments by their income or tax year, the same shape plus `"action"` (the income row's, `DIVIDEND` or `DIVIDEND_IN_LIEU`) and `"category"` (the one the books book the income in; its slip boxes are the audit's);
- `tjs t1135 --json`: each property gains `assumed_withholding` (true when its income holds such a payment);
- the year's lock (`filed/YYYY.json`) of a year with such a payment gains `assumed_withholding`, `[{"account", "symbol", "date", "action", "income"}]`, where `date` is the income date the books count it in (December 31 for a listed RIC's January dividend counted the year before) and `income` the gross in the base currency.
A books file in `work/` or a gains file whose row holds another value in `withholding_basis` stops each command that reads it (exit 2), `tjs fx-cash`, `tjs sum`, `tjs estimate`, `taxjson-diff` and `tjs close-year` (nothing written) included: run `tjs run` again. `tjs close-year` now exits 2, not 1, when the estimate it computes the carry-forwards with stops on an input it cannot read, as `tjs amt` and `tjs instalments` do.

RBC Direct, with `fx_cash_ledger = "v2"`: the FX-on-cash ledger now says where such a payment's inferred tax is spent from foreign cash, and that the FX gain on it and the cost carried into the next year rest on the rate (TJ-6178). No figure moves but one: a lock that begins with a byte order mark is read by the next year as `tjs check-filed` reads it. Before, the next year's ledger v2 refused such a lock (NOT COMPUTED, no reportable figure, no close recorded); now its figures are those of the same lock without the mark. The income views are unchanged, and `reliable` stays true where the ledger reconciles. A ledger that does not compute (a statement that does not reconcile, say) still lists the year's payments, names its problems, and says that nothing is carried. For `--json` readers, every key below is added (schema_version stays):
- `tjs fx-cash --ledger v2 --json`: `assumed_withholding` (always; `[]` when none), the payments the year's figures rest on, each a marked TAX leg the ledger walked, as its row gives it: `{"account", "book", "symbol", "date", "income_date", "tax_date", "currency", "action", "tax", "rate", "source", "id"}` (`date` the day the cash came; `income_date` and `tax_date` the dates `tjs divs-sum` counts its income and its tax in; `action` `DIVIDEND` or `DIVIDEND_IN_LIEU`, what the tax was withheld on; `tax` the inferred tax in the payment's currency, negative for a reversal, whose tax comes back, 0.00 where it rounds to zero (the payment's gross alone moved the cash); `id` the row's, or, where the books give none or two rows share one, its export and its place among that export's marked TAX rows, `"rbc.csv #2"`), plus `"fx_gain"` (the FX gain on its own spend in the year, in the base currency; null where the year spent none: a reversal, a zero tax, a payment the opening carried), `"in_gain"` (true: the year's gain rests on it, through a disposal or a debt repaid; a kept withdrawal only takes cost out), `"opening"` (true: the prior year's close carried it in the opening cost), `"closing"` (true: the close carries it on; never on a ledger that does not compute, whose close `tjs close-year` does not record), and `"pool"`, `"debt"` and `"transit"` (what its cost is in: the currency's units, the book's debt, units in transit between your own accounts); for a payment the opening carried on a debt, `book` is the book that opens owing it; an `opening` entry taken from such a close gains `assumed_withholding: true`; `close` gains `assumed_withholding` (only when there is one), each payment's fields with `"pool"` and `"debt"` (for a debt, `book` is the book that owes it); the income views' own `assumed_withholding` (`tjs divs-sum --json`, `tjs slip-audit --json`) is unchanged;
- `tjs fx-cash --ledger v2 --events --json`: the event of the spend gains `withholding_basis = "assumed"`; `tjs fx-cash --ledger v1 --events --json` (the default ledger) too (`tjs fx-cash --ledger v1 --json` has no events);
- in Canada, `tjs sum --json` and `tjs estimate --json`: `filing.fx_cash.assumed_withholding` where `filing.fx_cash` is the ledger v2's (the same list); a US project's `filing.fx_cash` is null;
- the year's lock (`filed/YYYY.json`): `fx_cash_v2.assumed_withholding`, the close's list, so the next year's opening says it. A list that is null, a payment short of a field, or one resting on what the close does not hold makes the lock damaged: `tjs check-filed` says so and the next year's ledger computes nothing, naming the record to restore or re-close. The next year's ledger reads the record as `tjs check-filed` does, so a key written twice anywhere in it now stops the next year too, and a lock that begins with a byte order mark is read by the next year as `tjs check-filed` reads it.

A year closed by an earlier release has no such list: its next year's `tjs fx-cash` says nothing about the payments its opening cost rests on. To record them, re-close that year with this release (`tjs close-year --force` in its project, after `tjs check-filed` there reports no drift). Then check which lock the next year reads: its own `filed/<year-1>.json`, or the file its `[settings] prior_year_record` names. Where that is a copy, refresh it from the re-closed lock (or point `prior_year_record` at the re-closed lock itself), and `tjs run` in the next year's project.

RBC Direct: a ticker.map `WITHHOLD SYMBOL PERCENT [since=YYYY-MM-DD]` line books a net-only dividend at the payer's rate instead of the assumed 15% (TJ-6176); a `.tt` line keeps the assumed rate's mark, `withholding=assumed_15%` (TJ-6177). Nothing moves until you add a line: with one, that symbol's payments move to the payer's figures (net 80 at 20%: gross 94.12 -> 100.00, foreign tax 14.12 -> 20.00), and with them the income, the foreign tax credit, `tjs slip-audit`'s comparison and the FX-on-cash figures; `WITHHOLD SYMBOL 15` keeps the figures and quiets the warning. Write the symbol the warning names (the one `tjs divs` shows, unless a dated rename or a TOBASE line moves the payment later); `tjs run` names a line it cannot apply and the symbol to write. A year already closed keeps what its lock recorded until it is closed again. For `--json` readers (schema_version stays):
- the books' rows, and the rows of `tjs divs --json`, `tjs dil --json` and `tjs events --json`: both rows of every net-only payment carry `withholding_symbol` (the symbol a WITHHOLD line is read under), a reversal that took its payment's rate `withholding_reverses` (that payment's date); those of a payment a WITHHOLD line applied to carry `withholding_basis = "stated"` (a second value beside `"assumed"`; a reader that refused any value but `"assumed"` must take it), `withholding_rate` (the line's rate as a fraction, 0.2 for 20; 0 for 0) and `withholding_line` (`"ticker.map:1: WITHHOLD ZZQX.US 20"`, as it read when the run applied it); each key is absent on every other row;
- the gains files' (`work/<account>_gains.json`) marked income entries carry `withholding_symbol`, a reversal's `withholding_reverses` and, on a reversal and the payment it reverses, `withholding_pair` (the id of the other), each only where it applies;
- an assumed dividend's `net_amount` is its export's net (two on one day, or a reversal and a re-post on one day, were moved by a fraction of a cent or more); `gross_amount` and the TAX rows are unchanged;
- `tjs slip-audit --json`: `stated_withholding`, only when a stated payment's income or tax is of the year, each entry `assumed_withholding`'s keys (`rate` the line's) plus `line`, the line the rows record;
- a stated payment is in no `assumed_withholding` list (`tjs divs-sum --json`, `tjs dil-sum --json`, `tjs slip-audit --json`, `tjs fx-cash --ledger v2 --json`, `tjs sum --json`, `tjs estimate --json`, the lock), and the `readiness` advisory is not said for it; a reversal and the payment it reverses, both of the year, are in none of these lists but `tjs fx-cash`'s, assumed or not, from one export or two, on one day or two (with no WITHHOLD line too: the run's warning, `tjs sum`, `tjs estimate` and `tjs close-year` count two payments fewer for each such pair, and a lock written now holds neither); from `.tt` lines both are listed;
- the lock's `assumed_withholding` entries name an interlisted payment a TOBASE line converts by the listing the export gives (the warning's), not the base one.

`.tt` files: `taxjson-convert-tt` and `tjs events` now end the DIVIDEND, DIVIDEND_IN_LIEU and TAX lines of an assumed payment with `withholding=assumed_15%`. A file converted, or lines copied from `tjs events`, before this release have no mark and read as the payer's own figures, with no warning: convert the books again (or add the mark to those lines) to keep it, or, where the payer's statement gives the payment's gross and tax, write those with no mark. A line that carries the mark with figures you edited is refused until the mark is deleted, and so is a marked dividend copied without its TAX line (`tjs divs` shows no TAX rows: copy the `tjs events` lines).

In Canada, Schedule 3 adds its figures exactly before the cent (TJ-5334, TJ-5056): PROCEEDS and GAIN are each the figure as taxjson holds it (the exact sum of the gains file's figures, which hold four places) cut half up, never half up from a native amount times its rate, so a figure whose parts add to an exact half cent moves up a cent where a float sum had cut it down: a sale held as 818.6139 net and a 1.4911 commission, PROCEEDS 820.10 -> 820.11; a security sold for gains of 0.1, 0.7 and 0.005, GAIN 0.80 -> 0.81, with its line and the RETURN row; an account's realized gain of 0.805, 0.80 -> 0.81 in `tjs sum`, `tjs estimate`, the `.sum` report (its TOTAL row and its asset block), `tjs audit` and the lock; a `.sum` security row whose gains add to -42.525, TOTAL_GAIN -42.52 -> -42.53 and TOTAL_COST a cent with it; losses of 0.10, 0.70 and 0.005 in three years carry forward as 0.81, 0.80 -> 0.81, and what a claim leaves of a carried loss on an exact half cent moves up a cent (50.025 less a claim of 49.99: 0.03 -> 0.04); an ALLOWLOSS line's would-be denial is its sale's, cut once, as `tjs sum` says it (0.04 -> 0.03). The ACB, the row's residual, takes a cent where the cuts leave one (653.40 -> 653.41 in the first example), but on a sale it is never below 0.00: OUTLAYS gives what it lacks (a fully denied sale whose commission of 1.25 is over its price of 1.00: ACB -0.25 -> 0.00, OUTLAYS 1.25 -> 1.00), and a row with nothing left to give keeps its GAIN and says the cells do not foot (a gain of 1.005 on proceeds of 1.004: GAIN 1.00 -> 1.01; `tjs gains-base --json` (schema_version stays) says it in each row's new `unfooted`). The books are refused until they are rebuilt (the books in work/ were built by another taxjson): before upgrading, keep `tjs form-export --json > before.json` (and the lock, `filed/`); after upgrading, run `tjs run`, then compare `tjs form-export --json` with it. `tjs check-filed` does not show every move: it compares each account's Schedule 3 lines and realized figures with the lock and reports one that moved by more than a cent (`margin: form line 13200 filed … -> now …`). It cannot see the combined line of the return, whose rows add a security's sales across accounts before the cut: two accounts whose lines each moved a cent can move the return's line by two cents while check-filed says OK, and an account's line can be reported when the return's line did not move. The kept export against the new one shows what the return moves; what to do about a return already filed is for the CRA's guidance or a tax professional.

In Canada, `tjs sum --json`, `tjs form-export --json` and
`tjs gains-cra --json` read one more kind of line into their `readiness`
(TJ-6086): a row the gains pass across accounts, the one filed, says "hits
an EMPTY pool" (or leaves as stranded basis) and no account's own pass
does, each own pass's line taking one alike of that pass's. Books that
read ready can now read `complete: false`, with one `conservation` issue a
symbol naming whose row it is and what to check, `tjs sum` then saying "1
conservation problem in the books" and the checklist's form-export step
asking for attention with that fix; a view of one account
(`tjs gains-cra <account> --json`) reads the rows of every account of that
pass. Such a row: a `[[distributions]]` row on a ticker only another
account's rename retired (the run warned "<account>'s count leaves out …":
add the `.tt` line it gives), a sale in one account of units another
holds, a broker's cost row between two accounts' copies of one rename,
merger or split, or on a ticker only another account's export renames or
merges, a crypto token renamed in one exchange's export.
docs/troubleshooting.md, "in no account's own pass", says what to check.
No figure moves.

Questrade: a split read against a holding whose trade is in two overlapping downloads written otherwise (its Symbol with and without the listing, `ZZQ` and `ZZQ.TO`), or that holds two trades whose descriptions differ only in spacing (TJ-6097): the split is read on the side the books hold. A forward split booked as a reverse split on a short (`SPLIT` 0.8 for a 6-for-5) is booked `SPLIT` 1.2, so the shares held after it rise (40 to 60 in the example) at the same total cost, and the gain on a later sale moves with the cost per share. A false "looks renamed" ATTENTION for such a holding stops.

A crypto account's wash-adjusted gains file that the last full run wrote and that was then removed is refused by `tjs sum`, `tjs estimate`, `tjs form-export`, `tjs carryover`, `tjs close-year` and the other commands that refuse stale books (exit 1), as an equity account's is, where they served the account's plain gains (TJ-6089). The views say it (`books_state` kind `stale-gains`) and `tjs checklist --run --only run-clean` exits 1 where it exited 0. With the run's record (`work/.deps/run.json`) removed or damaged, every book is refused as one no run lists (TJ-6185, below). No figure moves in a project whose last full run's files are in place. Run `tjs run` (no `--account`) and the command again.

`tjs run` stops (exit 2, where it warned and exited 0) when a refresh of the rates fails and `work/to_base.csv` is not the file a completed run wrote: its record (`work/.deps/to_base.csv.json`) does not hold its bytes as a completed run's (an older taxjson's file, a file of yours, a rate edited by hand, a stopped run's file) (TJ-6184). The error names the file; run `tjs run` again online: it moves the file to `work/kept/` and writes the rates anew (TJ-6212). A file a run that stopped wrote is said as that ("... is noted only by a `tjs run` that did not complete"), and a run online writes over it. A file that passes is kept, whole, as before, with the same warning, but the filing commands now refuse the books (exit 1, where they exited 0; kind `rates-not-refreshed`) until a run refreshes the rates: run online, no settings change needed. The run no longer records a kept file as one it wrote (TJ-6188), and `tjs clean` refuses (exit 2, nothing removed) a rates file no completed run's record holds, a first run's that stopped included (where it removed it as the run's): run `tjs run` online, then `tjs clean`. A project whose last run completed online sees no change.

`tjs run` asks for the rates again whenever `work/to_base.csv` lacks the source's own rate for the last day the books need one (TJ-6213: the project year's last day, or today while that year runs, or a later date in its exports), where it reused a file up to 3 days old: a row dated after the day of the last run converts at the rate the source published for it, so such a figure can move (an 18.00 USD dividend paid 2026-12-23 read 24.30, at the Bank's 2026-12-22 rate, until a run after the Bank published 1.4000). Online, a project of the year still running fetches more often, at most once an hour: on a weekday until the Bank publishes the day's rate (about 16:30 Toronto time), on a Bank holiday, and on every weekday for a currency Yahoo Finance gives (a day's rate is final the next day). A past year's project whose rates are published through its year asks nothing, unless its exports hold a later date. Offline, or after a download that failed, the rate cache's answer ends before the file, which the run keeps as it is and says so ("note: kept work/to_base.csv: the refresh gave less (...)"), where it wrote the shorter answer over it. A row dated today before the source publishes, or a trade settling after today, converts at the last published rate, as before, but the books no longer read clean meanwhile: see the next paragraph. The row for today of a Yahoo Finance pair now names the day its rate is from (a seventh column), as a Bank fill does.

The books read as not clean while a row is dated after the last rate its source has published (TJ-6213; the owner's decision of 2026-12-23), where they read clean: such a row (a dividend paid today before the Bank publishes, about 16:30 Toronto time; a trade settling after today) still converts at that rate, but the figure is provisional. `tjs run` warns in one line ("warning: 1 row dated after 2026-12-23, the last published USD->CAD rate, converted at it"; `tjs run --details` lists the rows), `tjs checklist --run` and the views say the same, and the filing commands, `tjs close-year` (`--force` too), `tjs amt` and `tjs instalments` refuse the books until a `tjs run` online after the source publishes the day's rate. `tjs sum` and `tjs estimate` refuse them only once the project's tax year has ended; while it runs they answer with the line as a warning, exit 0 (the owner's decision of 2026-12-23): for a project of the year still running, `tjs sum` after a trade gives its figures, provisional until the evening's run. A script reading `tjs sum --json` or `tjs estimate --json` tells such an answer by exit 0 with `books_state` not clean (kind `rates-not-published`). Only the rows whose figures land in the project's year (`[settings] year`, as the gains file them: Canada's settlement date, the US's trade date, income by its income date) or an earlier one count: filing last year while still trading, a row of this year refuses nothing, and the run says it in a line of its own ("... converted at it (not 2025's)"). A sheltered account's row refuses nothing (no filed figure reads it): the run says it in a line ending "(sheltered: in no filed figure)". When the rates end on a weekend or a holiday, the line names the day the source published ("converted at the last published USD->CAD rate, 2027-01-08's"). A script that reads `books_state`, or `tjs checklist --json`'s run-clean `problems`, meets the new kind `rates-not-published`.

The filing commands, where they reach their books check (`tjs sum`, `tjs estimate`, `tjs amt`, `tjs instalments`, `tjs gains-base`, `tjs gains-cra`, `tjs form-export`, `tjs t1135`, `tjs carryover`, `tjs handoff`, `tjs close-year`, `--force` too, and `tjs check-filed` for a year with a lock), refuse (exit 1, where they exited 0) a book in work/ that the last `tjs run`'s list (`work/.deps/run.json`) does not name as its account's, or any book of an account the last run skipped for no input (kind `unlisted-books`), a `work/to_base.csv` that is not the file the last run wrote and converted the books at (kind `rates-changed`), and rates a run kept after its refresh failed (kind `rates-not-refreshed`) (TJ-6185, TJ-6184). A work/ folder with no list (a taxjson that kept none, the list removed, a link, or one at odds with the checks beside it) refuses every book until one full `tjs run` (no `--account`) writes it; a full run clears it in a project whose every account has its export. Books of an account whose folder is now empty, or of an account taken out of taxjson.toml, stay refused until you put the export (or the table) back or move the books out of work/: figures that counted them are no longer served. A gains file named `_gains.json` is read by no command (`tjs gains-base` counted it). For scripts: an account's .tt file named `gains.tt` (its conversion `work/margin_tt_gains.json`) is no account's book any more, so `tjs gains-base --json` exits 0 with its gain (it exited 2 on an account `margin_tt`), `tjs stats --json` (schema_version stays), `tjs win-rates --json` (schema_version stays) and `tjs list --date DATE --json` (schema_version stays) exit 0 with their document (they exited 1 with none), and `tjs sum --json` and `tjs estimate --json` lose that account's row and the `subtotals.untyped` key it brought. `tjs checklist --run --only run-clean` exits 1 where it exited 0, its next step the problems' own cures; the views' `books_state` reads not clean with the three new kinds (added under the same schema, as docs/settings.md allows; `tjs list --json` (schema_version stays) and every other view's document: no key moves); `orphan-books` no longer names an account whose books are `unlisted-books`. The run's check of the filed years reads a year as not checked while such a book of any account is there (with `--strict` the run fails), and a run keeps a crypto account's wash file its record does not vouch for (it is refused, not removed, and no reader of the run's books reads it: the radar, the covered-call and LEAPS reports, the closing summary, the solver's check and the views (`tjs list`, `tjs stats`, `tjs win-rates`, `tjs winners`, `tjs wash-sales`, `tjs sanity`, `tjs audit`: TJ-6219) read the plain gains, so the run's exit, the views' figures and `reports/run_summary.json` are as without it; every full run says to move it out of work/, not to run again: TJ-6220).

The dividends `[[capital_gains_dividends]]` entries name whole (`"all"`, or an amount of at least their total) are box 18 in whole cents of the base currency, the year's total over the taxable accounts rounded once (TJ-6106). After `tjs run`, `tjs sum`'s CG-DIV, DIVIDEND and TOTAL, an account's `.sum` and the close-year lock can move by a cent an account: two accounts' USD 10.01 at 1.35 read 13.52 and 13.51 (27.03), where each read 13.51 (27.02) in `tjs sum`, the estimate's totals and close-year's `Box 18:` line. The estimate's own figure and `tjs carryover`'s slip gains do not move: they rounded the year once already. The estimate's taxable capital gain (`taxable_gain`), half the year's gain, can move by a cent where the year's box 18 is an odd number of cents: its half lands on the half cent, which the estimate's float sum rounds either way (13.51 -> 13.52 for 27.03, 13.51 -> 13.50 for 27.01; backlog TJ-6139). Such a dividend counts in its account's gross at its part, so the gross can move by a cent (13.5135, shown 13.51, now 13.52), and the account's DIVIDEND (the gross less box 18) is its other dividends. In its own currency it stays its amount (`tjs divs-sum`). `work/box18.json`'s rows carry `whole` (an added key; schema_version 1 stays); its base-currency `box18` is whole cents (13.52, not 13.5135). A year locked before the upgrade records each account's box 18 and gross as it rounded them; each is within a cent of the new figure, which `tjs check-filed` reads as no drift. A `.sum`'s INCOME SUMMARY, which adds the base book's dividends at six places, can now read a cent under its ticker table where the two agreed before: a USD 10.04 dividend named whole beside an ordinary USD 0.94 at 1.3457 reads 14.77 there, where it read 14.78, beside 14.78 in the ticker table, `tjs sum` and the lock (backlog TJ-6138).

An IB account whose combined statement of two broker accounts holds a
commission refund naming no account, where the two accounts' alike fills
are each in the account's own statement, books the refund once on a
re-run (TJ-6041): it is a FEE row again, outside the
trades' cost, where it came off both fills. Each of the two purchases' cost
(ACB) rises by the refund (a sale's proceeds fall by it), so a later gain
on them falls, or a loss grows, by up to twice the refund; the refund is in
the fees, and in the FX-on-cash ledger on its own date, as one row. The
run's note says "matches 2 trade(s) in the account's statements".

An IB account whose statements hold two alike fills (the same second,
symbol, quantity and price) in one statement and one copy of them in an
overlapping one, with a commission refund naming them, books the refund
as one FEE row on a re-run (TJ-6096). Where a purchase was booked once
more, the holding falls by its units and its cost (30 shares costing
302.00 become 20 costing 202.00 in the changelog's example), and a later
sale's gain or loss moves with them; where the refund came off one of the
two purchases, that purchase's cost rises by it and the refund is in the
fees, as one row.

An IB account whose overlapping statements hold one fill at two detail
levels, one statement exported at the Order level and the other at the
Trade (execution) level (TJ-6042): the fill is booked once on a re-run, at
its Order row, where its execution rows were booked beside it. Its units
and cost come out once (in the changelog's example 10 shares costing
101.00, where 20 costing 202.00 were booked), so the holdings, a later
sale's gain or loss and the superficial-loss checks move with them; a
cancellation (`Ca`) of the fill in both statements is applied once (16
shares become 8 in the changelog's example). Where the execution rows do
not match the other statement's Order rows exactly (other units bought or
sold, other proceeds or fees, a cancellation applied to the execution rows
alone, the rows of a combined statement naming no account, or a
commission refund naming an execution row), `tjs run` now stops (exit 1),
naming the two statements: export both again at one detail level (Order).

An IB statement that lists a fill at both detail levels (Order rows and
the execution-level Trade rows under them) whose execution rows are not
its Order rows exactly, the units, proceeds and fees of the buys and of
the sells, now stops `tjs run` (exit 1), naming the statement and the day
(TJ-6088). It was read when the day's net units agreed, so a same-day
round trip beside Order rows of the day's net (a stock's round trip and
another execution beside an Order row of that execution; a conversion's
round trip beside an Order row of 0) was lost: its gain or loss, or a
currency conversion's FX-on-cash gain or loss, was missing.
Export the statement again at one detail level (Order); the re-run books
the round trip.

Canada: a sale in fills now denies what the same sale in one row denies,
and every replacement takes its own part of a denial however small
(TJ-6101, TJ-6102; tax-logic CA-SL-08, CA-SL-09, CA-SL-10). Re-run
`tjs run`. A sale in several fills, with a replacement so small that each
fill's share of it was at the holding's zero (a millionth of a share),
now denies what one row denies: 2 shares sold in two fills of 1 at a loss
of 50000 each and 0.000002 bought back go from 0.00 to 0.10 denied, the
replacement's ACB from 0.10 to 0.20. After a split, replacement fills
each above the zero of their own units now take the denial as one fill of
their units does, where the run stopped (for a coin, the denial was added
to no ACB); so do a coin's small fills beside a large replacement.
Accounts that each keep a millionth of a share or less of the
replacements at day 30 now take their own parts, where the run stopped
or, for a sale in fills, nothing was denied: 0.0000008 kept in the
taxable account and 0.0000008 in an RRSP give 0.04 added to the taxable
ACB and 0.04 lost for good. A registered account's small part is now lost
for good where it was added to the taxable ACB: 0.000014 bought in the
taxable account and 0.000006 in an RRSP after a 10-for-1 split move 0.03
from the taxable ACB (0.17 to 0.14) to lost for good. Replacement fills
each at or under the zero of their own units still count for nothing
(TJ-6141): 0.000002 bought back in two fills of 0.000001 denies nothing,
where one fill denies 0.10. Only books whose replacements are a few
millionths of a share (for a coin, a tiny fraction of the units sold)
move, and a cent only where such units carry it.

The gains files' `loss_overrides` records now keep an `ALLOWLOSS` sale's
units whole (TJ-6108): a sale's `qty` (it was cut to nine places:
0.000012346 for 0.0000123456), `fill_of` and each `settle_apart` sale's
units (cut to four: 15.6667 for 15.66671, 0 for 0.0000358023).
`tjs sum --json` `filing_positions` `qty` reads the same way. Nothing to
do: `tjs run` writes them.

Canada: the superficial-loss rule now treats the fills of one trade day
that settle on different days as separate sales, each with its own 30-day
window counted from its own settlement date (TJ-5995, tax-logic CA-SL-08).
Fills that settle on the same day are one sale, as before. Re-run `tjs
run`: a year with such a sale can move either way. A fill that was drawn
on a purchase in another fill's window only is now drawn on its own
window's purchases: in the changelog's example, a loss of 150.00 moves
from denied for good to added to the rebuy's ACB (500.00 to 650.00). One
purchase inside both fills' windows now backs each fill (CA-SL-08: one
held unit may back two sales' denials). 50 units rebought on 2025-02-20
after the two 50-unit fills denied 50.00 + 75.00 (ACB 375.00); they now
deny 100.00 + 150.00 (ACB 500.00). Take three fills, two settling together
and one two days later, with 60 units rebought in the last one's window
only: the last fill's denial goes from 60.00 to 150.00 (ACB 360.00 to
450.00). The gain on the return and the replacement's ACB move by the same
amount. Only Canadian books with fills of one trade day settling on
different days move. Fills of one trade day normally settle together, so
this is rare in a broker's export (a corrected or re-booked fill, or a
`.tt` row with a settlement date of its own). An `ALLOWLOSS` line on such
a sale now names none, or two, and the run stops:
- A line dated with the trade date and the sale's total units, as
  docs/settings.md said to write, named the whole sale. Now it names none.
  The message lists the fills' sales by their settlement dates, with each
  one's denied amount: "the 100 units of XYZ.TO sold 2025-02-06 in account
  margin are 2 sales that settle on different days: one line per denied
  sale, dated its settlement date (2025-02-07: 50 units, 100.00 denied;
  2025-02-10: 50 units, 150.00 denied)". A sale whose window holds no
  purchase reads "no denied loss" there and takes no line.
- A line dated with the trade date and no units also named the whole sale.
  It now names two sales when both fills are denied ("names 2 denied sales
  of ..."); the message gives the line that names each alone, here each
  dated its settlement date. When only one is denied, it names that one
  and applies to it.

Write one line per denied sale, each dated with that sale's settlement
date. A line dated one fill's settlement date now names that fill's sale
(it stopped the run before). In a US project, an `ALLOWLOSS` line on a
same-day sale whose fills settle on different days reads them the same
way; the US wash-sale figures do not move.

Canada, crypto: a superficial loss whose replacement was bought in fills
of about a billionth of a unit or less (a split repurchase, a dust sweep)
is now added to those fills' ACB (TJ-5997). It was denied and placed on no
replacement, so the later sale's gain was higher by the denied part: in
the changelog's example the year's total gain moves from -49.80 to -49.90
(the later sale's gain from 0.10 to 0.00). Re-run `tjs run`; nothing else
to do. For shares the allocation's zero is now a millionth of a share, as
the denial's is. A rest under it goes to the next replacement that can
take it, as before, or else to the last one taken; nothing moves that a
return shows. If the run stops with "the superficial loss of the ... sale
settling ... (...) denies ... but its replacements take ...", that is a
taxjson bug: report it with that line (docs/troubleshooting.md). `tjs
wash-radar` reads such coin fills as backing a loss sale today, where it
said CLEAR. A purchase counts toward the denial only above both zeros, the
one for the units sold and its own (TJ-6048): a coin fill under the first
read a denial of a few millionths of a cent placed on no replacement; no
cent moves.

US: `tjs wash-radar` reads a buy of 1e-8 units or less as backing no loss
sale, as the US engine does (TJ-6047): such a sale reads CLEAR where it
read EXITABLE (a taxable account's buy) or CAUTION (an IRA's). No figure
moves.

A command chain with a later part that is not a command with only its own
options (`tjs events -- 30d`, `tjs events -- sum --bogus`, `tjs events --
sum -h`: "'30d' is not a valid command in this chain — nothing was
executed") now exits 2, a usage error, as `tjs 30d` does, with or without
`--json`; it exited 1. Nothing is run, as before. `tjs t1135` with a
ticker.map that is neither a file, a link nor a folder (a named pipe)
exits 2 too, where it exited 1. A script that tests for exit 1 there tests
for 2 (TJ-6005).

A `.tt` BUYSELL of fewer than 1e-9 units is now said, or refused (TJ-6007).
A coin line of such a size (5e-10 units) is still booked as written in
Canada, so no figure moves. It is now a `Warning:` on every run, and a
line you wrote stops `tjs run --strict` and leaves the books not clean
(`tt-dust` in `books_state` and the checklist's run-clean step): fold it
into a fill of the same day, its units and its total added to that
line's (no cent moves), or remove it; in the US, enter the trade with its
real units. The network fee `tjs crypto-sends`
writes for a send that arrived short by less than 1e-9 units is said
with the send it comes from and stops nothing. A share line of such a
size, which was booked with no word, now stops the run (exit 1): correct
the quantity or delete the line. In a US project such a coin line was,
and is, left out of the lots; the run now says so on the console, and
`tjs check-tt` lists it as a line the run does not book. `tjs check-tt`
reports the coin line as a warning and the share line as an error (exit
1), where it said every line parsed.

A `[[capital_gains_dividends]]` entry whose amount is shared by several
dividends is now split in whole cents (TJ-5993). That is an entry naming
no account, over each taxable account's dividends, or one account's
several dividends. After `tjs run`, a cent can move between accounts:
25.01 over two accounts gives 12.51 and 12.50, where each said 12.50. `tjs
sum`'s CG-DIV and DIVIDEND totals now equal the entry and the gross less
the entry (25.01 and 174.99, where they said 25.00 and 175.00). The
accounts are given their cents first and each account's dividends then
share them, so an account moves by a cent at most, however many dividends
it has. `work/box18.json` keeps its schema (`schema_version` 1); each
row's `box18` is now whole cents of the row's currency (12.51, not
12.505). A year locked before the upgrade keeps each account's box 18 as
it rounded it (12.50 and 12.50). `tjs check-filed` reads a cent or less as
no drift, so the lock still matches, with the one exception below. An
entry in USD is split in whole US cents. Its CAD figures are its exact
shares at each dividend's own rate. Their total is rounded once, so each
entry's CAD total is as before (25.01 USD at 1.35: 33.76). With two or
more such entries in a year, the year's CAD total is the sum of each
entry's rounded total and can be a cent from before: 0.04 USD and 0.24 USD
at 1.35 over two accounts give 0.05 + 0.32 = 0.37, where 0.38 was shown.
Each entry's total is shared over the accounts and their dividends as the
US cents are, so each account stays within a cent of what a lock made
before recorded (0.19 and 0.18, where each read 0.19).

The exception: an account whose dividends of the symbol net to nothing in
the entry's currency (a dividend reversed in full) now takes none of the
entry. Before, it took the difference the rates of its two rows made: 0.25
CAD for 500.00 USD paid at 1.4312 and reversed at 1.3907, with an entry of
2.00 USD shared with 160.00 USD of other dividends. The year's CAD total
falls by as much (3.13 -> 2.88). On a year locked before, `tjs
check-filed` names that account's box 18 as drift (0.25 -> 0.00): amend
the return, or refresh the lock with `tjs close-year`. An entry in CAD
does not move here, as the two rows cancel.

A split, rename or merger at one ratio that two accounts report on two
dates is applied on the earlier date, in Canada and the US (TJ-5991): a
registered or affiliated account's export (or `.tt` line) dating it before
the taxable account's copy, or two taxable accounts dating it differently.
A rename or merger, at one ratio or at several, is applied on a taxable
account's later row where an account trades the old ticker up to it before
its own rename row (a trade on or after an account's own rename row stays
that account's late row, booked as a RENAME line's `late=` says: a
separate security while undeclared); where the accounts trade both tickers
between, the earlier date stands and the run says so. What a re-run can
move:
- a taxable trade of the security between the two dates is counted in
  post-split shares once: before, a purchase there was split again. The
  gain moves (in the case of an independent review (2026-12-12), selling
  all 100: 183.33 becomes 100.00 and the 20 shares left go); with shares
  left, the account's quantity and cost in its gains file, `tjs list` and
  the year-end holdings move to the pool's (selling 50 of them: 70 at
  291.67 becomes 50 at 250.00, and the gain 91.67 becomes 50.00); `tjs
  list --date` on a day from the earlier copy's date on follows the pool
  too (on 2025-04-01 in that case, 120 at 500.00 becomes 100 at 500.00;
  on 2025-02-04, 60 at 500.00 becomes 100 at 500.00);
- two taxable accounts dating one split differently, the later one trading
  between the dates: the pool already took the earlier date; the later
  account's quantity and cost in its gains file and `tjs list` move to its
  share of the pool, and the run's "blended … per-account split accounts
  for" warning goes (margin's copy 2025-02-03, cash's 2025-02-05, cash
  buying 20 on 2025-02-04: cash's 50 at 250.00 becomes 30 at 150.00,
  beside margin's 80 at 400.00, the pool's 110 at 550.00);
- two taxable accounts dating one rename differently, the later one buying
  the old ticker between: the purchase stayed under the old ticker in the
  pool, and the run warned twice ("blended ZZQ.TO holds 10 but the
  per-account split accounts for only 0", "blended ZZR.TO holds 20 but …
  30"); every share is now renamed on the later row's date. The pool's
  holdings move (20 ZZR.TO at 200.00 and 10 ZZQ.TO at 100.00 become 30
  ZZR.TO at 300.00) and the warnings go; `tjs list` stays (margin 25
  ZZR.TO at 250.00); where every share is sold, the gain moves (90.00 with
  10 shares short becomes 110.00). A merger at several ratios, folded into
  one row, moves the same way (cash 5 to 5 on 2025-02-03, margin 60 to 63
  on 2025-02-05 with 20 bought on 2025-02-04, 34 sold: the gain 82.47
  becomes 133.00, the pool's 13 ZZR.TO at 124.47 and 20 ZZQ.TO at 100.00
  become 34 ZZR.TO at 275.00, and the two warnings go). A run that stopped
  because such a purchase, executed before the earlier row, settled after
  it ("the RENAME-split dated … falls between the … execution and …
  settlement") computes (selling every share: 110.00);
- two taxable accounts dating one rename differently and trading both
  tickers between (the later one buying the old ticker, the other selling
  the new): the pool stays on the earlier date, as before; the later
  account's quantity and cost in its wash-adjusted gains file and `tjs
  list` move to its share of the pool (margin's 25 ZZR.TO at 250.00
  becomes 15 ZZR.TO at 150.00 and 10 ZZQ.TO at 100.00), and the run's two
  "blended … per-account split accounts for" warnings give way to one
  ATTENTION line naming both rows;
- a superficial loss whose 30-day window ends between the two dates: the
  earlier copy brings the event inside the window, and a denial can appear.
  A loss of 500.00 on 100 ZZR.TO sold on 2025-01-04, beside 40 ZZQ.TO held
  in the taxable account and 20 in an RRSP, whose exchange to ZZR.TO the
  taxable copy dates 2025-02-05 (day 32) and the RRSP's 2025-02-03 (day
  30): allowed in full before; now 300.00 of it is denied (60 shares), of
  which 100.00 for good, the loss is 200.00 and the 40 ZZR.TO cost 600.00.
  The other way, an account buying the old ticker between, before its own
  later row, takes the event to that row and a denial can go: the same
  loss beside 40 ZZQ.TO in margin and 5 in cash, cash's exchange row dated
  2025-02-03 (day 30) and margin's 2025-02-05 (day 32), margin buying one
  ZZQ.TO on 2025-02-04: 225.00 denied (45 shares) before, none now (the
  loss is 500.00).
- the walks of an account's own rows that run after the gains follow the
  moment applied (TJ-6029): `tjs t1135`'s cost amounts of a Canadian
  issuer's shares held with a custodian outside Canada (the account's
  share of the pool, from its units each day: margin's copy 2025-02-05,
  another taxable account's 2025-02-03, margin buying 20 on 2025-02-04
  and selling 50 on 2025-05-01, the maximum cost 600.00 becomes 500.00
  and its date, `max_total_date`, 2025-02-05 becomes 2025-02-04; the
  year-end cost 350.00 becomes 250.00; with two taxable accounts dating
  it differently this was already off on the last release). A rename
  booked so by two accounts held with a custodian outside Canada, both
  tickers traded between, moves the same way: a maximum total of 450.00
  on 2025-01-01 and year-end costs of 0.00, 17.89 and 152.11 become
  550.00 on 2025-02-04 and 100.00, 20.00 and 150.00, `tjs list`'s. Where
  only the date moves, `max_total_date` moves alone. The wash radar's
  TAXABLE count (70 becomes 50, or 90 becomes 70 over the two taxable
  accounts; `tjs sell-check`'s advisory names the count: "of your 120
  shares" becomes 100). `tjs splits`' held before and after (60 -> 120
  becomes 40 -> 80, with a line naming the date applied, and a "booked
  on two dates" note naming it too); its flags follow the new holdings
  (a 1-for-2 consolidation, 5 of 40 shares sold between the copies: 35
  -> 17.5 and `FRACTION`, "1 split(s) need attention", become 40 -> 20
  and none). `tjs spinoffs`' shares held now. In a US project a split is
  taken at its clock time, as the US engine takes it: stamped 20:25 with
  20 bought that morning, `tjs splits`' held 40 -> 80 becomes 60 -> 120,
  in a project of one account too; and of two taxable accounts' copies
  of one date stamped 00:00 and 20:25, the second account by name buying
  20 that morning, the copy the engine walks (the first account's by
  name) sets the time for both: stamped 00:00, the radar's 90 becomes
  70; stamped 20:25, `tjs splits`' 40 -> 80 becomes 60 -> 120 and the
  radar's 70 becomes 90 (a line says "applied at <time>"). `tjs sanity`
  still compares a statement dated on or after the date the run applied
  the split, up to the books' end, with the account's own copy; where
  the statement shows the engine's figure, it says so in place of the
  `tjs opening` or `tjs audit` advice. A `[[distributions]]` row's
  record-date count follows the moment applied too (TJ-6029), and is
  what the gains run across accounts holds (and below, TJ-6058,
  TJ-6061). TJ-6029's book, 0.10 a share on 2025-06-30:
  "70 sh x 0.1/sh", 7.00, becomes "50 sh x 0.1/sh", 5.00, and margin's
  cost in that pass 257.00 becomes 255.00 (two taxable accounts, cash's
  copy first: the same for margin; cash's 2.00 stays). The count can go
  up too: a record date between the two copies now counts the split (on
  2025-02-04, "60 sh", 6.00, becomes "100 sh", 10.00). A sale after the
  record date moves its gain by the adjustment's change, so a closed
  year can read `filed <year> DRIFTED vs <year>.json` on the next `tjs
  run`, and `tjs check-filed` exits 1 (margin's realized 44.00 becomes
  45.00, form line 13200 too): the filed figure was computed on the old
  count, the run's on the shares the pool held. Check the drift; then
  amend the return or re-close the year (`tjs close-year --force` in its
  project). With the year's last sale before the record date, the
  year-end cost moves and the lock stays OK (it compares the realized
  gain). A rename two accounts date differently, the record date between
  them: the ADJUST can change ticker, to the new one with its ATTENTION
  line ("the taxable accounts trade both … between: applied on …") gone,
  the cost it adds no longer lost to the pool (4.00 on ZZQ.TO, costs
  50.06 and 150.17, becomes 4.00 on ZZR.TO, costs 50.50 and 151.50), or
  to the old one where the run applies the rename on the later date; the
  date the run applies the rename on can move with it (`split_dates`).
  In a US project the count takes a day by the clock, as the US engine
  does (US-DATE-13): a split stamped 20:25 scales that morning's
  purchase, where every split came before the day's trades (one account,
  its evening split and a purchase that morning, a `.tt` line or an
  export with no settle date: "50 sh x 0.1/sh", 5.00, becomes "70 sh x
  0.1/sh", 7.00), and another account's copy of the same date stamped
  otherwise is counted at the moment the engine applies it. With
  `[[distributions]]` in taxjson.toml, `tjs run` merges every taxable
  equity account before it applies any account's distributions: the
  console shows each account's merge under its header, then the rest of
  its steps under its header again ("==> margin  (taxable,
  [[distributions]] and gains)"). Each merge is kept as
  `work/.<account>_merged.json`, and `work/<account>_base.json`'s record
  (work/.deps) names every taxable equity account's merged book and
  `work/sheltered_base.json`: the record shows what the count was sized
  with. `tjs run --account` sizes on the other accounts' merged books
  and `work/sheltered_base.json` as the last run left them (no
  registered book where no registered account is configured), and says
  so where it can matter ("single-account run (margin): its
  [[distributions]] were sized with the books of cash as the last run
  left them"). A split only another taxable account's books report is
  counted too (TJ-6058, below); a rename only they report is not (nor a
  split the account's own rows hold none of on the record date), and a
  warning names it, with the `.tt` line to add at the other account's
  date and time ("[[distributions]] ZZR.TO 2025-06-30: margin's count
  leaves out cash's rename ZZQ.TO -> ZZR.TO of 2025-02-02").
  `taxjson-apply-distributions` run by hand takes `--book`
  (another taxable account's book, repeated), `--sheltered` and
  `--per-account-basis`, which `tjs run` passes, with `--country`;
  without them it sizes on the account's own book alone, as before.
The note "booked on two dates … applied ONCE, on" names the date applied
(a taxable account's own later row's, for a rename kept on it). Where
every copy carries the same date, nothing moves. Where the earliest copy
is a taxable account's, the pool moves only for a rename or merger an
account still trades under the old ticker after it, before its own later
row (the third item); another taxable account's holdings can move (the
second and the fourth).

`work/.blend_gains_wash.json` gains a top-level key, `split_dates`, where
a taxable account's split row is applied on a date that account's own rows
would not give it, or in a US project a time (the US engine takes a day by
the clock), or in a Canadian project a time a trade settling after that
day reads (TJ-6061): {the row's id: {"date": the date applied, "time": its clock
time}}, the moment the engine applied the event at (the kept copy's date
and time); the key is absent otherwise (an account whose earliest copy is
on the date applied, in a US project at its time, needs none, so one
account's own copies of a split or rename write no key).
`taxjson-split-gains` and `tjs list --date` read it, so each account's
holdings walk the split on that date. In a project only the blended pass's
document carries it (an account's own pass reads that account's books
alone); `taxjson-gains` run by hand over several accounts' books writes it
too. Nothing else in these files changes.

A `[[distributions]]` row's record-date count now counts a split that only
another taxable account's export reports, in Canada and the US, and in a
US project one that only a registered account's export reports, at the
moment the gains run across accounts applies it (TJ-6058). cash, 10 ZZQ.TO
bought on 2024-10-01 and no split row, beside margin's 2:1 split of
2025-02-05, 0.10 a share on 2025-06-30: "10 sh x 0.1/sh", 1.00, becomes
"20 sh x 0.1/sh", 2.00, and the costs in the pass across accounts, cash
101.80 and margin 407.20, become 102.00 and 408.00 (the pool's 509.00
becomes 510.00; `tjs list`, `tjs list --date` and `tjs roc` follow). A US
project, margin holding 10 ZZQ, selling 4 after a 2:1 split only its IRA's
export reports: "6 sh", 0.60, becomes "16 sh", 1.60, and margin's lots
80.60 become 81.60. A rename only another account reports moves nothing,
nor a split where the account's own rows hold none of the security on the
record date (it sold the shares it held before the split, or more): each is said,
as before, with the `.tt` line to add. In Canada, of two taxable copies of
one split on one date at different times with a purchase that day settling
later, the count, `tjs list --date`, `tjs roc` and each account's share of
the pool now take the purchase as the engine does, on the time of the copy
it keeps (the first taxable account's by name; TJ-6061): margin's "36 sh x
0.1/sh", 3.60, becomes "30 sh x 0.1/sh", 3.00, its cost in the pass 188.00
becomes 156.33 and cash's 125.33 becomes 125.07 (the pool's 282.00 becomes
281.40), `tjs list --date`'s 36 becomes 30, the run's "blended ZZQ.TO
holds 54 but the per-account split accounts for 60 — 6 MORE than the pool"
warning goes, and a new line says both readings ("warning: ATTENTION:
split: ZZQ.TO x2 is booked on 2025-02-03 at 00:00:00 (cash) and at
20:25:00 (margin): applied ONCE, at 00:00:00 (the copy kept)", with the
trade and its units at each time): compare the trade's account's statement
(backlog TJ-6082). A sale after the record date moves its gain by the
adjustment's change, so a closed year can read `filed <year> DRIFTED vs
<year>.json` on the next `tjs run`, and `tjs check-filed` exits 1: check
the drift, then amend the return or re-close the year (`tjs close-year
--force` in its project). A Canadian gains file's `split_dates`
(work/.blend_gains_wash.json) now also names such a copy, at the kept
copy's date and time, where a taxable trade executed between the two times
settles after the day. `work/<account>_base.json` gains a metadata key,
`distribution_splits_from`, the accounts whose split its count added
(absent where none; the merged `work/.blend_base.json` carries it under
its sources), and `tjs run --account` names those accounts' books of the
last run ("single-account run (cash): its [[distributions]] were sized
with the books of margin as the last run left them"), where it said
nothing when the account's own books hold no split.

`tjs t1135`: on a day a Canadian share held with a custodian outside
Canada splits, the custody row's maximum cost can rise or fall where the
account trades the share that day or a purchase of it settles then. It
rises where the account buys and sells after the split: 40 shares split
2-for-1, then 30 bought at 2.00 and 100 sold that day, gave 400.00 (on the
year's first day) where 460.00 (on the split's day) is right. It falls
where the day's end overstated a step: 40 shares split 2-for-1 and 20
bought at 1.00 that day, beside another taxable account's 10, gave 500.00
where 433.33 is right; with that account's purchase settling on the
split's day, 600.00 where 442.86 is right; the account's own purchase of
20 traded on 2025-01-31 and settling on the split's day, 2025-02-03, in
place of the day's purchase, 520.00 where 445.71 is right. A later copy of
the split from a second source (TWO-SOURCES) on a day the account trades
moves it too: copies of 2025-02-03 and 2025-02-05, the account buying 30
at 2.00 and selling 100 on 2025-02-05 beside another taxable account's 10,
400.00 becomes 473.85. Each step of the day is now placed beside the split
(of the copy the engine walked, CA-DATE-14, CA-CORP-12). The year-end cost
does not move. Re-run `tjs run`, then `tjs t1135`.

In Canada, a merger whose accounts received different ratios, with a
registered or affiliated account's row dated before the taxable account's,
now renames the taxable pool (TJ-5990). Where the sale of the new shares
showed a gain of 0.00 and the run warned "blended <OLD> holds … but the
per-account split accounts for only 0", a re-run moves the cost to the new
shares and books their sale against it: the gain moves (0.00 becomes
104.00 in the review's case) and the two warnings are gone. A run that
stopped with "… contain no exchange row" for such a merger computes now,
and so does one that stopped because a taxable purchase settled between
the two rows' dates (the taxable account's own date is kept then).

In Canada, the shares a registered or affiliated account received in such
a merger count at its own ratio in the superficial-loss rule (TJ-5996).
A loss whose window holds the merger can move its denied units, its denied
amount, the part lost for good and the loss itself: up where the account's
own ratio is above the holdings-weighted one (it received more than was
counted), down where it is below. For example, taxable 3 to 3 beside
registered 60 to 63, after a loss of 500.00 on 100 shares: 315.00 denied
becomes 330.00, of it 300.00 lost for good becomes 315.00, and the loss
185.00 becomes 170.00; registered 12 to 12 beside taxable 40 to 42: 273.00
becomes 270.00, 63.00 becomes 60.00 and the loss 227.00 becomes 230.00.
The taxable pool's ratio does not move. This paragraph's change does not
touch a merger at one ratio in every account, or any split.

In Canada, the same holds for such a merger written without an exchange election (`.tt` SPLIT lines with a new ticker), and a registered or affiliated account's own row of the merger now says whether it exchanged its shares (TJ-6030). A loss whose window holds the merger can move its denied units, its denied amount, the part lost for good and the loss itself. Registered 12 to 12 beside taxable 40 to 42, the 12 old shares bought in the window, then a loss of 22.00 on the 42 new shares: 12.6 denied units become 12, 6.60 lost for good becomes 6.29 and the loss 15.40 becomes 15.71. Where the registered account's row elects the exchange (`sheltered_default`) and the taxable account's names none, the shares it received inside a loss's window now replace: a loss of 500.00 on 100 shares, allowed in full, becomes 440.00, with 60.00 lost for good. The other way round, a loss before the merger whose window holds the registered account's purchase of the old shares, exchanged before day 30, is no longer denied, as with both rows elected: 10 denied units and 50.00 lost for good become none, and the loss 0.00 becomes 50.00. A registered or affiliated account that held the old shares of such a merger with no row of its own still counts them at the pool's ratio (12.48 at 1.04; docs/limits.md): where a loss's window reads them, add the account's row as a `.tt` SPLIT line at the ratio its broker delivered, then `tjs run`. The taxable pool's ratio does not move.

In Canada, a merger whose accounts received different ratios weighs its ratio on the holdings as the pool books them (TJ-6087): a split on its earliest copy's date, a trade settling after a split in post-split shares, an earlier such merger at each account's own ratio. Where a split's copies are dated apart with a trade between, a trade settles across a split before the merger, or an earlier merger's rows are dated apart, a re-run moves the ratio, the shares the pool receives and the gains and holdings after it: 1321.94 with 0.4 shares left becomes 1320.00 with none, 552.50 with 0.375 short becomes 560.00, 599.56 becomes 600.00 in the review's cases. The US engine's symbol-wide lots move alike (the engine API only: `tjs run` takes per-account lots for the US, and no US figure it files moves). A run whose pool's delivery differs from the accounts' own positions now warns on the console ("warning: ATTENTION: merger: <OLD> to <NEW> on <date>: the pool receives …"), naming the cause it sees: an account also short of the shares (report the sales of the new ticker after it by hand), or weights that count units the walk does not book (check each account's rows of the old ticker before the merger against its statement).

In Canada, after a merger whose accounts received different ratios, a sale with the broker's close mark (an IB sale coded C) sells the account's own delivery (TJ-6098): where an account sold its whole delivery so marked, the gain and the holdings left move (564.29 with 0.461538 shares and 4.29 of cost left becomes 560.00 and nothing in the review's case; through `tjs run`, 430.77 with 0.461538 left and 12 shares "at an unknown cost, NOT in `tjs sum`" become 435.56 and 124.44).

In Canada, after a move of your own between two taxable accounts, the sender's trades made by the move's date that settle after it (a purchase, a sale, shares by an option's assignment) are read before the move, as when they settle on their trade date (TJ-6152). Where a later sale or purchase in the sender or the receiver carries the broker's close or open mark (an IB row coded C, C;O or O), or the sender also holds a short with the open mark, re-run `tjs run`: the gain and its date, the shares left short and the sales reported by hand can move (92.00 with 12 short becomes 236.00 and nothing, 330.64 with 12 left becomes 224.00, 174.00 with 5 short becomes 234.00 in the changelog's cases), and a merger at different ratios after such a move no longer warns that the books are off when they are not. Books with no such move, or none of whose marked rows read the sender's position after it, do not move. Two cases still read the sender's or the receiver's position as the settlement dates leave it: a trade of another account dated after the move that settles before the sender's, and the receiver's own trade made before the move that settles after it.

An IB account where a later statement's commission refund names two fills
alike in second, symbol, quantity and price, held by one statement, books
the refund once on a re-run (TJ-5992): it is a FEE row again, outside the
trades' cost, where it came off both fills. Each of the two purchases' cost
(ACB) rises by the refund (a sale's proceeds fall by it), so a later gain on
them falls, or a loss grows, by up to twice the refund; the refund is in the
fees, and in the FX-on-cash ledger on its own date, as one row. The run's
note says "matches 2 trade(s) in the account's statements".

An IB statement whose Forex conversions are at the Trade (execution) level
while another category (a stock) has Order rows (TJ-5999): its conversions
enter the FX-on-cash ledger on a re-run. `tjs cash` lists their `FXCONV`
events, and `tjs fx-cash --ledger v2` and `reports/fx_cash.rpt`
(`fx_cash_gains = true`) show their gain or loss where they showed none, so
the year's foreign-exchange gain and the foreign cash balances move with
them. That holds with no Cash Report section in the statement too. Such a
statement whose conversions did not net to nothing in each currency stopped
`tjs run` with "parsed rows do not reconcile with IB's own Cash Report"
(exit 1); it is read now. The other way round, a statement whose Cash Report
leaves out such an execution-level conversion, which was read, now stops
with that error (exit 1): export it again. The cash events are now the
conversions the parse books (TJ-4451): one whose Asset Category is padded (a
space before `Forex`) enters the ledger where it was left out, and the Order
row of a fill under a Trades Header row whose tags are padded, which the
parse leaves UNBOOKED (said in the run), leaves it: book it by hand.

Questrade: a split read against a holding with two alike fills of one day,
one in each of two overlapping downloads, told apart only by their clock,
settlement date, price or booked net (TJ-5998): the split is read on the
side the books hold. A forward split booked as a reverse split on a short
(`SPLIT` 0.8 for a 6-for-5) is booked `SPLIT` 1.2, so the shares held after
it rise (40 to 60 in the example) at the same total cost, and the gain on a
later sale moves with the cost per share. A false "looks renamed" ATTENTION
for such a holding stops.

No figure moves in a project whose last full run read its inputs undisturbed: a re-run writes the same books,
reports and JSON documents. What changes is which books the commands that refuse stale books accept (`tjs sum`,
`tjs estimate`, `tjs amt`, `tjs instalments`, `tjs cash`, `tjs gains-base`, `tjs gains-cra`, `tjs form-export`,
`tjs t1135`, `tjs carryover`, `tjs handoff`, `tjs check-filed`, `tjs close-year`, and find-missing-history's
`--write-missing-history` and `--write-purchases`):

- An elections file, a crypto send decision (`sends.json`), a `crypto_sends.tt` or taxjson.toml saved while a full
  `tjs run` was working, other than by the run itself, now makes the run warn "N input(s) changed while this run
  read them", and those commands refuse (exit 1, "inputs changed since the last full run (edited while that run
  read it: ...)") until the next full run. Before, such a save was recorded as what the books were built from and
  the earlier figures were served at exit 0 (TJ-5994).
- An input edited while a run read it stays stale until the next full run, even put back as it was, also for the
  write flags when it is a file they write themselves (TJ-6001).
- A wash file in work/ copied over or restored since the last full run is refused (TJ-6000).
- A taxable account with an activity export or a `.tt` in `inputs/<account>/` and no gains file in work/ is
  refused by those commands, as `tjs form-export` refused it (TJ-6002): `tjs sum` exits 1 where it left the
  account's gains out at exit 0, and `tjs carryover` exits 1 where it exited 0 with `books_state` clean (its
  figure was whole: it reads the base books).
- A taxable account whose folder holds nothing a run builds books from (a positions report only, files the run
  does not read, or nothing) is refused by `tjs sum`, `tjs form-export`, `tjs gains-cra`, `tjs t1135`, `tjs
  close-year` and `tjs carryover` in one sentence naming the cure (its activity export for the year, one with no
  rows if it had no trades, or a `.tt`; or its table taken out of taxjson.toml), and the views list it (kind
  `no-activity-input`) (TJ-6002). Exit codes that move: with a positions report only, `tjs sum` 0 to 1, `tjs
  carryover` 2 to 1 and `tjs cash` 1 to 0 (with the warning and `books_state` not clean), while `tjs form-export`,
  `tjs gains-cra`, `tjs t1135` and `tjs close-year` stay at 1 in the new words; with an empty folder all six
  commands 0 to 1 (`tjs close-year` locked the year without the account), and the views' `books_state` clean to
  not clean. A project from `tjs init` whose taxable `crypto` account (or any other) keeps a folder with no export
  (its README only) is refused until it has an export or its `[accounts.NAME]` table is removed; the message names
  the table. A registered account with only a positions report is listed as `unreported`, as before. Where such an
  account is the only taxable one, `tjs carryover`, `tjs form-export`, `tjs gains-cra` and `tjs close-year` give
  that sentence in place of "no taxable account has inputs" or "no taxable gains files in work/" (exit 1 as
  before). `tjs audit` beside another taxable account's books exits 0 where it exited 1 for an account with a
  positions report only ("not audited — no books for bbb"), its warning naming the account. Where the account is
  the only taxable one, `tjs cash` and `tjs audit` warn in that sentence and still exit 1, finding no taxable
  books ("no native transaction files in work", "no computed books in work/").
- A full run removes the books a run that stopped or failed wrote for an account whose export was then taken out,
  its table kept or taken out too, as it removes a completed run's (TJ-6038): figures that counted them move (`tjs
  sum`, `tjs form-export` and `tjs carryover` without the account's sales; a crypto account's from an export no
  longer in inputs/ were counted), or the commands refuse the account as one with no input (TJ-6002), and `tjs
  close-year` no longer files them. The run's "STILL EXIST" warning about them is gone, and so, for an account
  whose table was taken out, is "work/ carries artifacts for account(s) not in taxjson.toml" (`orphan-books` in
  the views until that run).
- The plain gains file of an account with no wash pass (a crypto account) that is not the file the last run wrote
  is refused, and `tjs close-year --force` never locks it (TJ-6038).
- An elections file or crypto send decision saved from another shell while a stage of the run that may write it is
  running (`tjs elections --set` while the corporate-action prompt waits, `tjs crypto-sends --set` while any
  crypto account's crypto-sends stage runs) makes the run warn and those commands refuse, as a save at any other
  time of the run does (TJ-6035).

`tjs cash` refuses only through its cash events' check, so for a gains file that is missing or not the last full
run's (TJ-6002, TJ-6000, TJ-6038, a stale wash file: TJ-6003) it warns and exits 0 with `books_state` not clean,
as the views do: it reads no gains file. `tjs checklist`'s run-clean step reads attention, not done, for a stale
or replaced wash file (TJ-6003) and for each case above, so `tjs checklist --run --only run-clean` exits 1 where
it exited 0.

In each case run `tjs run` (no `--account`) and the command again; for an account with nothing a run builds books
from, first save its export or delete its table, as the refusal says. No key of any command's JSON document and no
`schema_version` moves. `books_state.problems` has three new kinds (added under the same schema, as
docs/settings.md allows: a script that meets a kind it does not know treats the books as not clean):
`no-activity-input` and `no-gains-file` (TJ-6002), and `stale-gains`, which a view's document now lists where its
warning named a stale wash file and the document read clean (TJ-6003), and so does the warning of every command
that checks its books, some where they said nothing before (`tjs audit` of a wash file edited by hand now says it
is not the file the last wash pass wrote, beside its error naming the damaged row); a script that reads only
`books_state.clean` sees `false` there now. A taxable account with no gains file or no activity input is no longer
listed as `unreported` or `unblended` beside it (a registered or affiliated account with a positions report only
stays `unreported`, as before). `tjs sum` reads the gains file in place of a report in work/ that is not the file
the last run wrote, so its figures are `tjs form-export`'s (TJ-6051); the refusal's text adds the label "edited
while that run read it", and the run's warning reads "The books may hold either version, so they are recorded as
stale until the next full run, even with the file put back: run `tjs run` again."

A US split that scales no lots, because its listing held none in any
taxable account when it applied (long or short), is said now (TJ-5970), in
the Canadian engine's words: `Warning: Split: <SYMBOL>: the SPLIT of
<ratio> scales no units: none held on <date>`, once: with several taxable
accounts by the full `tjs run`'s pass across them (not by `tjs run
--account`), with one by its own pass; crypto accounts each by their own,
or by the pass across them once a move of coins joins them. No figure
moves and `tjs run --strict` does not stop on it; where `tjs list` shows a
holding at its count before the split, `tjs run --details` says what to
do. In both countries a hand `.tt` line is named by its file and line in
that warning and in Canada's marked-cover warning (`hand.tt:3`, was
`hand.tt`; TJ-5971), and a split row renaming to another security than
your same-day `.tt` line renames to is said where it was not (TJ-6006).
The captured `.diag` and `.sum` text moves with them; no figure, exit code
or JSON document does.

In `tjs sum --json`, `tjs estimate --json` and `tjs gains-base --json`,
every money cell of the FOR THE RETURN rows is now a float, never written
as `-0.0`, and so is every Form 8949 part total there
(`filing.parts_8949`) and in `tjs form-export --json` (`part_I_totals`,
`part_II_totals`, `groups[].totals`) (TJ-5932).
`filing.totals.permanently_denied` and `filing.totals.denied_contribution`
in a year with no taxable sale, a US project's Form 8949 columns
(`proceeds`, `cost`, `adjustment`, `gain` of `filing.totals` and of each
`filing.accounts` row) with no sale, and form-export's totals of a part
with no row were the integer `0`; a US column or part total whose lines
add to a float a hair below zero was `-0.0`. Each is `0.0` now. No value
changes and no `schema_version` moves (each is a JSON number either way):
a script that tested a cell's type, or the sign of a zero, now reads one
form. A lock close-year writes from then on records such a Form 8949 line
as `0.0` where it recorded `-0.0`; every reader adds and compares it by
value.

A Questrade commission refund (an `ADJ` rebate naming a symbol) that
taxjson netted into a purchase can be UNBOOKED after the upgrade
(TJ-5944). That happens where the account's exports also hold a Buy or
Sell of the same listing under a cash Activity Type (Deposits, Withdrawals
or Contributions) that names it another way: for example a Buy of SYN.TO
under Trades, a Buy of bare `SYN` in USD under Trades, and a Buy of bare
`SYN` in CAD under Deposits, which is booked as SYN.TO. taxjson read that
last row as a trade of SYN.US, so the refund had one trade of SYN.TO to go
to. It is now a trade of the listing it is booked on, so the refund has
two: `Warning: UNBOOKED: [row=...] ... tied to no one trade: 2 trades of
SYN.TO on or before its date could be the one it refunds — NOT booked.`
Until you book it, the purchase's cost keeps the whole commission, so it
is higher by the refund. Book it with the `.tt` line the UNBOOKED line
names, ending with its `row=` key, against the trade the rebate is for.
`tjs run --strict` stops on the line until then.

A Canadian split that scales no units, because its listing held none when
it applied (long or short), is said now (TJ-5945, TJ-5946): `Warning:
Split: <SYMBOL>: the SPLIT of <ratio> scales no units: none held on
<date>`, once, where the pool is: with several taxable accounts of a kind
(equity, or crypto) by the full `tjs run`'s pass across them (not by `tjs
run --account`), with one of its kind, or a registered account, by its own
pass. No figure moves and `tjs run --strict` does not stop on it. Where
`tjs list` shows the holding at its count before the split, `tjs run
--details` says what to do: the units' purchase is missing (`tjs
find-missing-history`), or, where another listing of the ticker holds
units and books no split of its own, the split may be of those units (book
it there too, as a `.tt` SPLIT line on the split's own day). A hand SPLIT
line goes on the split's own day: one off it with a trade of its listing
between it and the broker's row no longer takes the warning away.

An RBC Direct or Questrade account whose exports hold a trade rebate under
a cash activity (RBC: `ADJ - ACCOUNT ADJUSTMENT CAF - TRADE REBATES`;
Questrade: an `ADJ` row under Deposits, Withdrawals or Contributions whose
description starts with `TRADE REBATE` or `COMMISSION REBATE`) reads it as
a commission refund now, where it was a deposit taxjson said nothing of.
Three things can follow, and `tjs run` shows which:

- **`tjs run` stops** when a `.tt` file holds a `CASHMOVE` line you added
  for such a rebate (the FX-on-cash ledger v2 asked for one while the row
  was a deposit): `Error: N .tt CASHMOVE line(s) declare a deposit or a
  withdrawal for a row that is a commission refund`, with each line's file
  and line number. The line no longer declares anything and would add the
  rebate's cash a second time, so the run stops on it whatever its amount,
  its year and the ledger setting. Delete each line named and run again;
  nothing replaces it. Do this first. The run stops once each account's
  books are rebuilt: `tjs gains` already shows the new reading (below),
  while `tjs sum`, `tjs cash` and `tjs fx-cash` refuse until a full run
  goes through.
- **A figure moves** when the row names its trade: the security it names
  has exactly one trade in its broker account, in the account's exports,
  on or before its date, and that trade is a purchase or a sale with a
  commission at least the refund, in the refund's currency. A trade that
  two overlapping downloads hold is one trade, however each writes its
  symbol; any other row of the security that books shares or carries a
  commission (an assignment's leg, a reinvested dividend, a transfer)
  counts as a trade too, and then nothing is netted. That trade's
  commission is lower by the refund: a purchase's cost, and so the gain of
  the sales from that pool, or a sale's proceeds, changes by the refund at
  the rate of the day the books order the trade on (its settlement date in
  a Canadian project), and `tjs fees` shows the lower commission. The
  account's `.diag` has the note "a commission refund of … is booked
  against the trade its row names". Before, a row that named a symbol was
  an UNBOOKED line ("an UNCLASSIFIED row that moves cash", or Questrade's
  "not an action the parser knows"); that line goes.
- **A new `Warning: UNBOOKED:` line** for every other such row, the usual
  RBC row with no symbol among them: "a commission refund (a trade rebate)
  tied to no one trade: …". `tjs run --strict` stops on it, and the
  checklist's run-clean step and `tjs close-year` count it, until you book
  it: one `.tt` line on the symbol of the trade it refunds, `ADJUST <date>
  <time> <SYMBOL> <CUR> -<refund> row=<key>`, minus the refund in the
  refund's currency (the run stops on a keyed line of another action,
  amount, sign or currency, and says how to book a rebate that refunds
  several trades). The run's advice names the date for the project's
  country: a purchase's line takes the purchase's settlement date in a
  Canadian project, under either `tax_date`, and its trade date in a US
  one, at a time after the purchase's, never the rebate's day. In Canada
  the refund then takes the purchase's rate, as a rebate that names its
  trade does (docs/troubleshooting.md has the entry). No gain moves until
  you do; the cost of that security is then lower by the refund. `tjs
  fees` still shows that trade's commission in full.

In a project that uses the FX-on-cash ledger v2 (`fx_cash_ledger = "v2"`)
the rebate's cash event changes too: it was a deposit the ledger asked you
to declare ("nothing says what it was"); it is now a credit at the day's
rate that needs no line, and a row booked against its trade moves no cash
of its own (the trade's row carries the refund; `tjs fx-cash --ledger v2
--cash-events` lists the row as `PARKED`). Once the `CASHMOVE` line is
gone the ledger's figures are the same as they were with a `CASHMOVE …
spot` declaration. `tjs cash --json` rows and the `cash_events` of `tjs
fx-cash --cash-events --json` carry a new key on such an entry, `"refund"`
(`"booked"` or `"unbooked"`); no other key changes.

A filed year whose trade takes a rebate is recomputed with the refund:
`tjs check-filed` (After an upgrade, step 4) compares it with what you
filed.

In a project that writes `reports/fx_cash.rpt` from the ledger v2
(`fx_cash_gains = true` and `fx_cash_ledger = "v2"`) and opens the year
from a prior year's close (`filed/<year-1>.json`, or the record
`prior_year_record` names, closed under the ledger v2), the books read
once as older than the inputs after the upgrade: "inputs changed since the
last full run (added: filed/ (prior year's foreign-cash close))",
on the checklist's run-clean step, and `tjs sum`, `tjs fx-cash`,
`tjs t1135` and the other commands that refuse stale books stop with it
(exit 1). Run `tjs run`, as after any upgrade. The run now records the
prior year's close among what the books were built from: closing the
prior year again with another cash close, or pointing `prior_year_record`
at a record with another close, makes the books stale until the next
`tjs run`, where `reports/fx_cash.rpt` kept the old opening pool with no
word. No figure of the books moves; the report's figures move only where
the prior year's close had changed since the last run (it then agrees
with `tjs fx-cash --ledger v2` again).

`tjs find-missing-history --json` is new (`schema_version` 1): the rows
the report asks you to fix, for one tax year. It exits 2 without a tax
year (`--year`, or `year` in taxjson.toml) and with
`--write-missing-history` or `--write-purchases`. `tjs checklist` now
judges its audit step from `tjs audit --json` and its missing-history
step from that document; the verdicts are as before, but for an audit
with no gains file to tie its dispositions to, which said done with 0
tied and now needs attention ("N disposition(s) not found in the gains
file"): run `tjs run`, then `tjs checklist --run`.

A run may show new `Warning: UNBOOKED:` lines, and `tjs run --strict`,
the checklist's run-clean step and `tjs close-year` then count them. Rows
that carry money or shares and that taxjson left out with at most a
"skipped N unclassified row(s)" count, or as quiet non-events, are now
named one by one, each with its key: an Interactive Brokers Fees row with
no date, a Transfers row of an asset category with no branch (a bond, a
fund) or with no symbol that moves units, a tender or cash-takeover row
with a positive quantity, a Corporate Actions row of cash on no quantity,
a `Ca` cancellation whose original is in none of the account's
statements, a row with a date or a symbol taken for a subtotal because a
cell was blank, a Data row with no Header row, a row under a row type IB
does not write; a Kraken Earn reward smaller than its fee and a pair of
cash priced in a coin; a Questrade deposit, withdrawal or chain leg with a
Commission or a Gross Amount; a Webull row of an action other than BUY or
SELL whose currency cell is blank or not USD or CAD; and, for every
broker, any row a branch of the parser skipped while one of its quantity,
amount or fee cells was not 0 ("the parser took the row for …"). No figure
moves until you book a row: the rows were not in the books before either.
For each line, read the row on the statement and book it in a `.tt` file
with its key (`row=<key>`; docs/troubleshooting.md, the entry that quotes
the line), after which it is counted no longer. One refusal is new: a
Webull row with a blank Action Code and a blank or third currency that has
a date, or a symbol with a quantity, price or proceeds, stops the parse (it
was a quiet non-event; the same row in USD or CAD already stopped it, and
the message now names the cells that made it a trade's row). A Webull
footer, total or page line (no date and no symbol) is a non-event, as
before. One warning is gone: the Interactive Brokers line "skipped N IB
Fees row(s) with no date and no 'for Mmm YYYY' hint (total: …)"; each such
row has its UNBOOKED line. One warning is new and is not counted by
`--strict`: `Warning: ATTENTION: <file>: line N: … 'MKT - MARK TO
MARKET': a mark-to-market cash journal is in neither the books nor the
account's cash events`, for an RBC Direct mark-to-market journal that
carries cash (check it against the statement; what taxjson should do
with it is not decided).

For a parser of your own (a class on `BaseBrokerage`): define
`money_of(row)`. A parse whose `classify` or `build` answers
`Outcome.skip` or `Outcome.nonevent` without it stops with a `TypeError`
that names the method, and `tjs parser-check` reports it whether or not
the fixture has a skipped row. A row object the parser's `read` returns
needs its export line as `line` and its cells as `cells`
(`parsers.protocol` `Row`): the template names an UNBOOKED row by them,
and a row that carries money and has neither is a `TypeError` too. A
non-event that carries money by design says why:
`Outcome.nonevent(label, money_ok="…")` (CONTRIBUTING.md, "Adding a
brokerage parser"). `count_skip` and `count_nonevent` now take a
required `money_ok` (why the rows may carry money and stay out of the
books), and a `recount` that moves rows to a skip, a non-event or a
reported row needs one on that Outcome: without it the parse stops with
a `TypeError` naming the call. An `Outcome.reported` answer stands when
your parser wrote that row's line first (`self.unbooked(...)`, or
`self.unbooked_key(...)` for a line of its own) or gives
`money_ok="…"`; otherwise the template asks `money_of` (a `TypeError`
without it) and writes a row that carries money as UNBOOKED itself.

With `[[capital_gains_dividends]]` entries, run `tjs run` once after the
upgrade: every command that shows T5 box 18 now reads the split the last
full run wrote (`work/box18.json`), and a file an older taxjson wrote has
no `native` key, so it is stale books until the run writes it again
(`tjs sum`, the estimate, `tjs carryover`, `tjs close-year` and the other
commands that refuse stale books exit 1; `tjs divs-sum`, `tjs plot-tax`,
`tjs slip-audit` and the other views warn and show no box 18 part). The
same holds for a `work/box18.json` that is missing, or edited or damaged
since the run wrote it. No figure moves on books a full run built. `tjs
divs-sum` with an entry that matches no dividend (taxjson.toml edited
since the run) no longer stops with exit 1 naming the entry: it warns
that the books are stale and reads the run's split, and `tjs run` names
the entry. `tjs slip-audit` leaves an audited account whose native book
(`work/<account>_raw.json`) is missing or cannot be read beside its base
book uncompared, and says so (exit 1, "a: no readable work/a_raw.json —
run `tjs run`"); `tjs run` builds it again. Without entries nothing
changes.

The `--json` of every command that checks the books it reads carries
`books_state`: the views, planning commands and checks that warn of stale
books (`tjs gains`, `tjs list`, `tjs sell-check`, `tjs harvest`,
`tjs audit`, `tjs sanity` and the others), and the filing-facing commands
that refuse them (`tjs sum`, `tjs estimate`, `tjs amt`,
`tjs instalments`, `tjs cash`, `tjs gains-base`, `tjs gains-cra`,
`tjs form-export`, `tjs t1135`, `tjs carryover`, `tjs handoff`), with
`tjs slip-audit --import-cra` and `tjs update-tobase-map`: each output of
these commands that reads the books. It is `{"clean": true, "problems": []}`, or
`"clean": false` with the problems the warning on stderr lists, in its
words. A script that uses a figure from these documents checks
`books_state.clean` first (an added key, `schema_version` unchanged; a
reader that refuses a key it does not know must allow this one). Nothing
else of the documents, and no exit code, changes: a command that refuses
stale books still prints nothing over them.

`tjs slip-audit --import-cra --write` refuses books older than the inputs
when it has a slip to add (exit 1, nothing written; it exited 0 and added
the slips it had placed from them): run `tjs run`, then import again.
Each problem of `books_state.problems` is an object now, `{"kind",
"text"}`, with `"year"` where the books of several years are read (`tjs
update-tobase-map` in the folder holding them; its text no longer starts
"2024: ") and `"project"`, the folder, where several projects' are, none
a year folder (`tjs check-tt` on files of two projects): `kind` is one of
a closed set (`src/taxjson/lib/run_problems.py`
names each: `inputs-changed`, `no-full-run`, `built-by-other-code`,
`run-stopped`, `validation-errors` and the rest), `text` the warning's
line, word for word. A script that read the problems as text reads
`p["text"]`, and one that told them apart by their words reads `p["kind"]`.
`books_state` is new since v4.0.2, so no `schema_version` moves for it.
`tjs sum --json` and `tjs estimate --json` no longer give
`run_state_problems` (a list of texts in v4.0.2): the same problems are
their `books_state.problems`, and each is a `run-state` issue of their
`readiness`. It is removed in their move to `schema_version` 2 in this
release (the box 18 dividend, above), the owner's decision of 2026-12-09:
a script that read it reads `books_state.problems` (`p["kind"]`,
`p["text"]`). Each `run-state` issue of `readiness` (`tjs sum`, `tjs estimate`, `tjs
form-export --json`) names its problem's kind in `problem` (an added key).
A record of the last full run that cannot be read is its own kind,
`record-unreadable` (it was told as `inputs-changed`), and its own text:
"work/.inputs_fingerprint.json cannot be read (...)", where it was
"inputs changed since the last full run (work/... cannot be read ...)".
The refusals of books older than the inputs say each problem in the words
the warning and `books_state` use: "inputs changed since the last full run
(changed: ...)" where they said "the books in work/ are older than the
inputs (changed: ...)", and after a `tjs run --account` with inputs changed
since, the change and "the last `tjs run` did not finish a full run ..." on
two lines (they were one). A script that matched the old words matches the
new ones, or better reads `books_state`. Each problem of `books_state` of
two projects whose folders name the same year (`tjs check-tt` on a file of
each) has `project`, its folder, not `year`. `tjs checklist --json` gives
the run-clean step's `problems` (`null` when it judged nothing: not
checked, or no reports yet; `[]` when none), and `tjs years --json` each
year's `changed_kind`: added keys.

`tjs update-tobase-map --json` is `schema_version` 2: before any run (no
books in `work/`, whatever a holdings file lists, or after a run with no
input) `changes_books` and
`added_in_books` are `null`, not `[]`, beside a new `books_built: false`,
and the text says the books are not built where it said nothing with a
tobase.map there. Read `books_built` before either list. Over several
years `books_built` is `null` when some years' books are built and others'
not: the lists are then the built years', and `books_not_built` names the
others; `books_unread` names a book it could not read (added keys; both
`[]` when there is none to name). `books_built` is new since v4.0.2, so its
`null` moves no number.

`tjs compare --save NAME` records the books' state in the snapshot it keeps,
as `tjs snapshot` does; `tjs compare --list --json` gives each snapshot's
`books_clean` (`null` when it recorded none: the run's own `prev`, the
reports as filed, a snapshot an older taxjson took), and `tjs compare
--json` the snapshot's recorded state as `books_before`, with a warning on
stderr when it was not clean (added keys; `schema_version` stays 1).
With `work/` removed by hand and the reports left, every command that checks
its books (the views, the planning commands and the checks, `tjs snapshot`,
`tjs compare`, `tjs check-tt`, `tjs update-tobase-map` ...) now warns that no
full run recorded them and says `"clean": false` in `books_state`, where it
read no books to judge and said clean; `tjs snapshot` records that state. No
exit code changes. `tjs run` builds the books again.

`tjs ticker-map --suggest --write` refuses books older than the inputs
(exit 1, nothing written; it appended the last run's suggestions under the
warning): run `tjs run`, then write again. A change of `ticker.map`
itself, by hand or by an earlier `--write`, does not count: the suggestions
are matched against the map as it is now.

`tjs snapshot` checks the books before it copies them: on books that are
not the clean result of the current inputs it prints the warning, copies
them all the same (a backup is never refused), and records their state in
the copy's `snapshot.json` and in `--json`, both under `books_state` (added
keys; `schema_version` stays 1).

`tjs slip-audit --import-cra` places no slip while the books of an account
a slip can go to cannot be read (a damaged or unreadable
`work/<account>_base.json` or native book): each slip is listed as not
placed, the account under "Books not read", and `--json` gains
`books_not_read` (an added key), and `--write` is refused, exit 1, nothing
written (with an account named, only its books count; an account whose
folder holds no input has none to read); it read such an account as one
with no books and placed the slip elsewhere. Run `tjs run`, then import
again.
`tjs check-tt` checks the books of the project whose files it reads, as
it sizes an option's `INKIND` line by the transfer rows of the last run's
parse: `tjs check-tt --json` carries `books_state` (an added key), and a
line the state bears on says it in its own warning (one that agrees, at
the parse's size or at the contract's own where the parse states none,
while its export is unread is a new warning, exit 0).
Whether the run read an export that states a contract size is judged by
its content, no longer by file times (the last full run's record, else the
parse's own stamp of the export; a record that cannot be read reads none
as read): an export replaced by a copy with an older
time and other content now makes such a line a warning (exit 0) until
`tjs run` reads it (it was judged at the old size), and one only touched
an error (exit 1) where the size says so, as `tjs run` refuses it (it was
a warning). An export the last run read that is gone from the inputs
(removed, renamed, or a file the run now skips) makes such a line a
warning too (exit 0) until `tjs run`, where it was judged at the size that
export stated: a line right at the contract's own size was an error (exit
1), and one agreeing at the removed export's size was `ok` with no word.
`tjs format-map` warns of stale books when it advises a `.tt`
`JOURNAL` line for a legacy `JOURNAL` line of ticker.map, which reads the
last run's holdings.
`tjs update-tobase-map` warns of stale books, naming the year of each
problem, and `tjs format-map` when it moves a dated `RENAME` line; neither
refuses, nor stops on another year's or the other country's books. `tjs
run --strict` stops on merged books with no validation verdict. Run-clean, the views' warning, `books_state` and `tjs
close-year` now count a crypto account's failed validation, an export
named with a space that parsed to no row, and a report with no validation
verdict ("no validation verdict in reports/<account>.sum"): books they
called clean before may now read as not clean, and `tjs close-year`
refuses them without `--force`. Fix what the run named, then `tjs run`.

The `--json` of `tjs divs-sum`, `tjs plot-tax` and `tjs slip-audit`
carries `box18_split`, which says whether the view took the box 18 split
the last `tjs run` wrote (`{"applied": true, "why": null}`) or shows no
box 18 part, and why (`"applied": false`): a script that sums dividends
from these documents checks `box18_split.applied` (an added key,
`schema_version` unchanged). After any `tjs run --account` in a project
with `[[capital_gains_dividends]]` entries the three views show no box 18
part until a full `tjs run` (`"why": "partial"`), and `work/box18.json`
of such a run, or of one stopped at corp-action elections, gains
`left_out`, `elections_pending` and `account_run` (added keys, its
`schema_version` unchanged; a full run's file has none of them).
`tjs elections --pending --json` always carries `wrong_country` (`[]`
for none, where the key was left out: a reader that checks the
document's keys exactly needs it added). Only on a build of the
unreleased tree from before this change (no release wrote such a file):
a `work/box18.json` that a `tjs run --account` wrote there does not say
an account run wrote it, and when that run left no entry out it reads as
a whole split until the next `tjs run`.

`tjs estimate` (its default view) builds its block from the summary's
figures: a refusal inside the estimate block (an `[instalments]` table it
cannot use) leaves the block's lines so far on stdout, no longer `tjs
sum`'s tables before them. With stdout a terminal, stderr redirected
(`2>file`) and `TAXJSON_WIDTH` unset, its stderr messages wrap at 120
columns, the width of a redirected stream, where they wrapped at the
terminal's. With the streams merged (`2>&1`), a stderr warning the block
gives (the carry-back's) lands where it is given, among the block's
lines, not before all of stdout. `tjs sanity --json` gains the key
`incomplete` (the counts its INCOMPLETE line says), in both its documents,
and `work/box18.json` gains `native`: added keys, their `schema_version`
unchanged (a reader that checks a document's keys exactly needs them
added). `tjs checklist` reads its sanity and elections steps from those
commands' JSON documents and exit codes, and its filed-lock step from
`tjs check-filed`'s exit code and the record it writes of how it ended;
its verdicts are as before, but when check-filed exits 1 and could write
no record (a full disk, a read-only `work/`): the filed-lock step then
needs attention, where an `error:` line in check-filed's text made it
blocked.

`taxjson-apply-distributions`, run by hand, now needs `--country canada`
or `--country usa` on a book that holds a stock dividend row that adds
units: without it the tool exits 2 ("a stock dividend row needs the
project's country"), where it read the book the Canadian way. `tjs run`
always passes the project's country: nothing changes for a project.

On a damaged versions folder some readings change; no tax figure moves,
and nothing is asked of you otherwise. A copy whose marker
(`.taxjson-pinned`) is not exactly one line and its newline is not
installed: if its checkout is still at its tag, `tjs versions` lists it
as `broken` and `tjs install vX.Y.Z` builds it again in place (`tjs
uninstall vX.Y.Z` also takes it). A copy that is `foreign` (a marker
naming another release, a folder that is a link, a marker whose checkout
is not at the tag) is left alone by `tjs install`, `tjs install
--rebuild` and `tjs uninstall`: move it out of the versions folder by
hand, then run `tjs install vX.Y.Z`. A recorded manager whose checkout
moved, was modified or lost its tag is refused (exit 2, "Nothing was
run."): do what the refusal names (see the troubleshooting entry). The
first `tjs install`, `tjs default` or `tjs upgrade` writes every installed
copy's shims and launchers again (shim-api 6, launcher-api 3).

Every `Warning: UNBOOKED: …` line now starts with the row's key,
`[row=FILE:LINE:HASH]`, and the Coinbase, Kraken, generic-importer and IB
corporate-action ones are one line per row instead of a count per file. A
row you booked by hand in a `.tt` file stays UNBOOKED until the booking line
ends with that key (`row=questrade_demo.csv:8:2af44b49bdb12f7a`, its hash
16 hex digits; in double quotes when the file's name holds a space, a `#`
or a quote); `tjs run --strict`, the checklist's run-clean step and `tjs
close-year` then stop counting it. The line books that row alone, and its
copy in an overlapping export of the same broker account (said on the
console): the same cells in another broker account's export, or the same
undated row on another year's statement, need a line of their own. Where
two exports of one broker account share too few booked rows to be read as
copies, the other row stays UNBOOKED with a line under it naming the booked
row: remove the older export or its overlap if it is the same row
downloaded twice, or book it with its own line (an ATTENTION line on every
run then asks you to be sure).
`tjs run` stops with exit 1 on a key that names no UNBOOKED row (the row
changed or is gone: use the key its line now prints, or remove the `row=`)
and on two lines booking one row. No figure moves; `--json` is unchanged; a
script that matched `N row(s)` in the old text now sees one line per row.

The UNBOOKED lines the run writes after the parse (a Questrade
distribution chain, an RBC spin-off's cash in lieu no sale books, a
crypto send with no fair value) now carry a key too, and a `.tt` line
ending with it books them. Every UNBOOKED line gives the row's facts
right after the key (`[row=questrade_demo.csv:8:2af44b49bdb12f7a] 2024-06-03
action 'ZZX' carries 125.00 CAD …`): the `<file> line N:` prefix is gone
(the key holds the file and line), and what to do comes once per file as
`note: book by hand (<file>): …`. A script that reads the console or
`work/*.diag` should read the key from `[row=…]` and treat the note as
advice, not a problem. A crypto-sends line with no key still starts
`<account>: crypto sends:`. A Kraken ledger row with an amount and a fee
is one line naming both. The transfer sidecar of a Kraken or Coinbase
account (`work/<account>_<broker>_transfers.json`) gains a `row_key` on
each row. No figure moves; `--json` and the exit codes are unchanged.

With `[[capital_gains_dividends]]` entries (Canada), the first `tjs run`
writes the T5 box 18 part of each named dividend into the `.sum` reports
(`of which T5 box 18`; the gross dividend does not move), and `tjs sum`
shows it in a new CG-DIV column, out of DIVIDEND: each account's DIVIDEND
drops by its box 18 amount and TOTAL does not move. `tjs sum --json` and
`tjs estimate --json` are now `schema_version` 2, because their `dividend`
changes meaning: it drops by that amount and a new `capital_gains_dividends`
key carries it (a script that read `dividend` as the broker's gross adds the
two; one that checks for `schema_version` 1 refuses both documents until it
is updated; without entries only the number changes). `tjs close-year`'s
Income and `tjs years`' (`--json` `totals.income`) leave the box 18 out
too, and `tjs years --json` is now `schema_version` 3 for the same
reason: a year's `totals.income` is the net of the box 18 its lock
records, given beside it as `totals.capital_gains_dividends` (`null` for
a lock that records none, closed before or without entries: its `income`
stays the gross), so one document can hold both meanings and the new key
says which (a script that read `income` as the gross adds the two; one
that checks for `schema_version` 2 refuses the document until it is
updated; without entries `capital_gains_dividends` is `null` and nothing
else changes); and a lock closed now records each account's under
`capital_gains_dividends` beside its gross `dividend` (an added key; the
lock's `schema_version` does not move), which `tjs check-filed` compares;
a year closed before keeps its lock as it is (its income the gross, no box
18 compared: close it again with `tjs close-year --force` only if you want
it checked). Editing an entry now makes the books stale until `tjs run`,
and an entry the run cannot apply stops `tjs run` (exit 1), where only the
views refused it; one whose symbol no input names stops a full run right
after the exports are read, before any book is built. For an account
renamed into the other kind (equity to crypto, or back) under the same
name, the views (`tjs sum`'s CG-DIV, the estimate, `tjs divs-sum`,
`tjs carryover`, `tjs close-year`, `tjs slip-audit`) now read the book of
the account's kind, as the run does, not one the other kind left in
`work/`: their box 18 figures may move to the `.sum` files' (and so may
the rows `tjs option-yield`, `tjs div-estimate`, `tjs gains-cra` and
`tjs fx-cash` read). Without entries nothing changes.

`tjs carryover` and `tjs t1135` now exit 1, nothing on stdout, where the
superficial-loss solver does not converge on their own walk of the
engine (they printed figures; t1135 passed the engine's warning on);
`tjs close-year` (no lock) and `tjs handoff` exit 1 where their year-end
walk does not converge; `tjs check-filed` exits 2 for a year whose
recompute does not converge, as for a recompute that failed, and the run's
filed-year check says the year could not be checked. `tjs audit`,
`tjs wash-sales --explain` and the views that build full-history books
warn and go on. `reports/run_summary.json` gains `solver_not_converged`
(a list of account names, `[]` on a clean run; a reader that checks the
file's keys exactly needs it added). `taxjson-audit` and `taxjson-explain`
gain `--registered-book`. No known book reaches the cap and no figure
moves.

In a project whose last `tjs run` had no input at all (every account's
folder empty), `tjs estimate`, `tjs instalments`, `tjs plot-tax` and
`tjs amt` now stop with exit 1 instead of exit 2, saying "the last run had
no input: …" (`amt`: "could not compute the estimate it builds on", with
that text under it); `tjs slip-audit`, `tjs close-year` and `tjs ticker-map
--suggest` keep exit 1 with that message. `tjs carryover` exits 2 (an
account with no base book) where an entry of `[[capital_gains_dividends]]`
for that account's dividends gave exit 1. The refusal of books a `tjs run
--account` or a stopped run left now says "the last `tjs run` did not
finish a full run" instead of "no full `tjs run` recorded what the books in
work/ were built from" (exit 1 as before); `tjs checklist --json`'s handoff
step gives the error as its `detail` and the fix as its `do`. `tjs
ticker-map --suggest` warns on stderr over stale books and refuses books of
the other country (exit 1, was 0). No figure moves; `--json` on stdout is
unchanged.

`tjs carryover` now refuses books older than the inputs, as `tjs sum` does
(exit 1, nothing on stdout, `--json` included), until a full `tjs run`; a
taxable account with inputs and no base book stops it with exit 2 every
time, and `--json` no longer gives `missing_books`: the document is
`schema_version` 3 (a script that checks for 2 refuses it until it is
updated; one that read `missing_books` reads the exit code instead; the
rest of the document is unchanged). With no
`work/.inputs_fingerprint.json` at all (books an older taxjson left), the
views warn "no full `tjs run` recorded what the books in work/ were built
from" (exit codes and `--json` unchanged) and the checklist's run-clean
step needs attention; one `tjs run` clears both.

`tjs handoff` now refuses books older than the inputs with exit 1 and nothing
on stdout (`--json` included), as `tjs sum` and `tjs carryover` do; it printed
its report under the banner (exit 0), or exited 2 with `carry_unchecked` when
a `[carryover] claimed` entry needed the ledger. find-missing-history's
`--write-missing-history` and `--write-purchases` refuse (exit 1, nothing
written) books no full run recorded. `tjs tips` prints the run-state banner
on stderr; its figures, `--json` and exit codes are unchanged.

`tjs checklist --run` may say attention on inputs-frozen where it said
done: an RBC Direct export with no "Date Range" line no longer proves a
quiet January. Re-export through January 31 with the range stated, or
accept it with `tjs checklist --done inputs-frozen --force`. The first
`tjs install`, `tjs default` or `tjs upgrade` writes every installed
copy's launcher scripts again (a line per copy).

`tjs run` now exits 1, with an `Error:` naming the account, when Canada's
superficial-loss solver did not converge on its books, with or without
`--strict`; the filing commands refuse those books (exit 1) and `tjs close-year`
refuses them with `--force` too. No known book reaches it and no figure moves; a
script or cron job that read exit 0 as done now sees 1 on such books
(docs/troubleshooting.md, "the superficial-loss solver did not converge").

The first `tjs run` after the upgrade removes what an earlier run left
outside the stage table and this run does not write: `reports/fx_cash.rpt`
when `fx_cash_gains` is off (said once: "removed reports/fx_cash.rpt, an
earlier run's"), and the exports of a run whose export fails part-way
(a file of yours in the exports folder stays). `reports/run_summary.json`
is written again by every full run. No figure moves; the exit codes and
`--json` are unchanged. A project whose `source_currencies` are all its
base currency gets a record for its empty `work/to_base.csv` (the first
run writes it once).

A re-run may show new `Warning: UNBOOKED: …` lines (a Questrade dividend, fee, interest or reinvestment row with a Net Amount of 0 and a Gross Amount or Commission; an IB Trades row of an asset category taxjson cannot book that has no Proceeds but units or a commission; an RBC row of an unknown activity with a Value beside an Amount of 0; a Coinbase row of an unknown type with cash and no quantity) and new `Warning: <file>: skipped N unclassified row(s)` lines (rows of an action or section no branch reads, which the run noted only in `work/*.diag` before). No figure moves: those rows were left out of the books before and still are. `tjs run --strict` now stops on each UNBOOKED row: book it in a `.tt` file (troubleshooting: "A row that carries cash was left out of the books with no console line"). The unclassified line alone does not stop `--strict`.

`tjs audit` and `tjs wash-sales --explain` now prepare the books exactly as
`tjs run` does. In most projects nothing they print changes. Two kinds of
books are different, both in a taxable account whose books hold TRANSFER
rows (broker rows kept with `transfers = true`, or TRANSFER lines of a
`.tt` file):

- A book the run accepts. Custody moves of one security that each cancel
  out, with a trade of it between them, each transfer row 35 days or less
  after the one before and more than 45 days from the first to the last:
  the run nets them; the views booked the rows as sales and purchases.
  `tjs audit` showed dispositions on the transfer-out dates, "is MISSING
  from the check file(s)", "in-scope totals do not tie" and exit 1. Its
  figures move to the run's: it now shows the books' dispositions and
  gains and exits 0 (`tjs audit --json`: `failed`, `total_gain`, `events`;
  `schema_version` stays 1), and the checklist's audit step is done.
  Nothing to do: the books were not affected.
- A book the run refuses. `tjs run` stops with "TRANSFER is not allowed in
  taxable accounts" and writes no figure for the account. The views walked
  the partial books and showed a gain, a loss or a denial of their own at
  exit 0. They now refuse the book ("the book holds N TRANSFER row(s) …
  TRANSFER is not allowed in a taxable account's book: `tjs run` stops on
  it"): `tjs audit` exits 1 where it exited 0 (the run's code for it, and
  `tjs wash-sales --explain`'s: one code for the views' refusal), prints no
  table, and says
  "not audited — <account>: the audit stopped at the error above" (`tjs
  audit --json`: `failed` true, `events` empty, the account under
  `not_audited` with the reason `stopped`); `tjs wash-sales --explain`
  exits 1 where it exited 0 and explains nothing; the checklist's audit
  step shows the message. Fix the rows as `tjs run`'s error says, and run
  again. `tjs audit --account NAME` stops the same way for a row left in
  another taxable account of the pool, also after a `tjs run --account
  NAME` that finished: the full `tjs run` stops on that book. A script
  that read a view's exit code or figures for such an account read figures
  the run never wrote.

A view's note about a taxable book's netted TRANSFER rows reads as the
run's: "(net-zero, no intervening sell)", where a view said "(net-zero
custody moves)". No figure of the books moves.

The stand-alone tools `taxjson-audit` and `taxjson-explain`, run by hand,
read the book they are given as a taxable account's. `--registered-book`
is new in this release (v4.0.2 and earlier do not have it): it says the
book is a registered account's (a TFSA's, an RRSP's, an IRA's, or
`work/sheltered_base.json`). Without it a book left with TRANSFER rows is
now refused (exit 1 from both tools, the message
naming the flag), where it was walked with the rows rewritten: add
`--registered-book` to a command line that gives such a book. `--no-wash`
is not the flag for it: `taxjson-explain --help` said so until now.

`tjs wash-sales NAME --explain` exits 2 for `sheltered`, which is never an
account (`work/sheltered_base.json` is the registered accounts' combined
book), and for one other NAME that is not in `[accounts]` though `work/`
has a book of that name: such a book was traced as a taxable account's, at
exit 0. A list of accounts that names `sheltered` exits 1.

No `--json` document holds a figure JSON cannot hold (NaN, an infinity)
any more, and the wash radar's `--json-out` file
(`reports/wash_radar_<account>.json`) neither: the command stops, exit 2,
writes nothing, and names the document and the figure's key path ("refusing
to write `tjs tips --json`: a non-finite figure (NaN or an infinity) at
rows[0].gain, which JSON cannot hold — it comes from a damaged input or a
bug in taxjson; nothing was written"). The views wrote null there; `tjs
checklist`, `tjs tips`, `tjs elections --pending`, `tjs find-missing-history`,
`tjs versions`, `tjs default`, `tjs compare-versions`, `tjs channels` and the
radar's file wrote a bare `NaN` token, which is not JSON; the filing
documents refused already. A script that read null or `NaN` as "no figure"
gets exit 2 and the line instead: find the damaged input it names (`tjs
checklist --run`, `tjs sanity`) and run `tjs run`, or report the bug.
`tjs run` writes the radar's file at its wash-radar step: such a figure there
stops the run at that step, exit 1 ("stopped at the taxjson-wash-radar step
for account margin: refusing to write --json-out ...: a non-finite figure
... at <key path>"), and the filing commands then refuse the books, which no
full run recorded, until the input the figure comes from is fixed and `tjs
run` finishes. A radar file an older taxjson wrote with a `NaN` in it is
refused by `tjs harvest`, naming it, until a run that finishes writes it
again (the owner's decision of 2026-12-10).

Exit codes: `taxjson-ccd-gains` and `taxjson-leaps-gains` reading stdin that
is not UTF-8, empty or not valid JSON exit 2, the table's code for an input
that cannot be read (they exited 1), and `python -m taxjson.bin._entry` with
no tool exits 2, a usage error (it exited 1). A script that told these apart
by 1 reads 2 (the owner's decision of 2026-12-10).

A Questrade stock split can book at another ratio after a re-run.
Questrade states a split as the shares received on the shares held, and
taxjson reads from the account's position whether the holding is long or
short (a short's split debits shares). That position read some rows
otherwise than the books: it left out a Buy or Sell row whose Activity Type
is not `Trades`, a TF6 row whose Activity Type is not `Transfers` (and
counted one on another currency's listing than the account's), and a row
of no known Action whose description says ASSIGNMENT or EXERCISE and that
carries cash; and it read a spin-off's or rights distribution's rows (DIS
rows that say SPINOFF, RTS DIST or RIGHTS DIST) one by one, by their
description, which names the parent: a leg with no ticker of its own
counted on the parent, and a chain whose placeholder has no Symbol netted
to nothing. A holding partly sold before the split then read on the wrong
side: 100 received in a spin-off, 40 sold, then `STK SPLIT ON 60 SHS` with
Quantity 30 booked `SPLIT 0.5` where it is 1.5. Run `tjs run`: the split's
ratio, the share count after it and the gains on later sales change (`tjs
events` shows the SPLIT row). The position is still the exports' rows: a
holding they do not hold whole (its purchase in a `.tt` line or in an
export not in the folder, a spin-off chain you booked by hand, trades under
a symbol a ticker.map line folds) read short in the same way, and its split
was booked inverted. Where the exports' rows net a short of another size
than the shares the split is on, or a spin-off chain whose booking taxjson
cannot place (two securities under one chain, legs of two broker accounts)
could turn the side, the split is now `UNBOOKED`, its warning naming both
ratios, and `tjs run --strict` stops on it: enter it by hand as a `.tt`
SPLIT line at the ratio of the holding's side, ending with the row= key the
warning names. So is the split of a real short the exports do not hold
whole (part of it sold short in a `.tt` line or in an export not in the
folder), which was booked right: its share count and `tjs run --strict`'s
exit code change until the SPLIT line is entered by hand or the missing
export is added. A later split of a holding you book by hand is refused so
too, and booked by hand too. A child whose listing its parent decides is
counted where the corporate-action stage books it, and its split booked.

A Questrade spin-off or rights leg is read by one rule now, by the parser
and by the corporate-action stage: a row of Action DIS, in any case, whose
description names the chain and no split or stock dividend, whatever its
Activity Type. What a re-run changes:

- A leg whose Action cell is `dis` (lower case), or whose Activity Type is
  `Trades`, `Transfers`, `Other` or `FX conversion`, is booked as the
  spin-off: its shares were in no holding (`dis`), or under Trades or
  Transfers the parent "traded under several listings" and an s.86.1
  election left the cost it moves in both the parent and the child (the
  parent's cost falls by it now), or under Transfers the leg was booked a
  second time as a transfer. The run asks the spin-off's election when it
  has none (`tjs elections`).
  A leg under Trades or Transfers gives the spin-off a new election id (the
  parent's ticker where its SEC# code was: `20250203-zzq-yys-4acc` for
  `20250203-k000001-yys-4acc`); an election saved under the old id is
  carried over to the new one by the next `tjs run` (inputs/<account>/
  elections.json is rewritten) and is not asked again. Its saved summary
  keeps the old words, so the run's FILING REQUIRED reminder still names the
  SEC# code (`K000001 → YYS.US`) until the election is set again.
- A row of a chain's words under Action `DIV`, and a chain with no Symbol at
  all (its placeholder alone), are `UNBOOKED` with their row key, and `tjs
  run --strict` stops: the first was announced as the stage's and booked by
  no one, the second was a warning in work/*.diag alone. Book the shares by
  hand in a `.tt` file, the line ending with the row= key the warning names.
  A later split of those shares in the export is then `UNBOOKED` too (the
  export's rows do not hold the shares you booked): book it by hand as well.
- A row whose words say a split or a stock dividend beside the chain's
  (`… SPINOFF ETF STK DIV ON 100 SHS`) is the parser's split or stock
  dividend alone: it was booked again by the stage as a spin-off.
- A leg with shares and cash on one row under an Activity Type other than
  Dividends stops the parse ("carries both a quantity … and cash"), as it
  did under Dividends; it was `UNBOOKED`. Split it into a share row at Net
  Amount 0.00 and a cash row. A leg with a blank Quantity moves nothing and
  is skipped, as before.

A Questrade row of Action `FXT`, or of Activity Type `FX conversion`, whose
Quantity is not 0 and that is no spin-off or rights leg ran quietly, as an
FX conversion's non-event: what it moves was in no holding, and `tjs run
--strict` passed. It is now `UNBOOKED` with its row key ("an FX conversion
row, and an FX conversion moves cash, not units — its units NOT booked (its
cash is still read as the conversion's, for `tjs fx-cash`)"), and `tjs run
--strict` stops on it: book the units it moves by hand in a `.tt` file, the
line ending with the row= key the warning names (its cash is read already).
A later split of that holding in the export is then `UNBOOKED` too: book it
by hand as well. No figure moves. A conversion row's Quantity that is not a
number now stops the parse, naming the line, where it stopped only the
account's FX-on-cash ledger: fix the cell in the export.

`tjs carryover`'s hidden `--filed-net` and `--on-books` are gone (exit 2, an unrecognized argument): they were close-year's and the estimate's hand-off, now an argument of the ledger they call (TJ-5639); a script that passed one drops it (`tjs carryover` shows a filed year's row as its lock records it), or runs `taxjson-carryover`, which keeps both.

`tjs estimate`'s hidden `--federal-only` is gone (exit 2, an unrecognized argument): it was close-year's hand-off to the estimate, now an argument of the estimate close-year calls (TJ-5915). `tjs close-year` still records federal-only carry-forwards, and says so, when the project has no province or one taxjson does not model. There is no federal-only `tjs estimate`: a script that passed the flag drops it, and the estimate refuses such a project as it did without the flag (the lock's `carryforwards` are close-year's federal-only figures).

`tjs sum --json`'s RETURN row (`filing.totals`, carried by `tjs estimate --json` and `tjs gains-base --json` too) is the computation `tjs gains-cra --json`'s `totals` read (TJ-5911): its Schedule 3 columns are always floats, `0.0` where a year with no taxable sale printed `0` and where lines that add to zero printed `-0.0`. No figure moves; a script that tested the type or the sign of a zero sees `0.0`.

A damaged taxable gains file behind FOR THE RETURN stops `tjs sum`, `tjs estimate` and `tjs gains-cra` (exit 2, as before) with the fix said once (TJ-5912): "The FOR THE RETURN block cannot leave a taxable account out.", and "Re-run `tjs run` to rebuild it." after it only when the reader's message does not say it already. Nothing to do: `tjs run` rebuilds the file.

With exports shared by every year, `tjs fetch`'s note of its downloads and `tjs find-missing-history --write-purchases`'s note of its drafts are the one note of a file written there (TJ-5914): on stderr (both were on stdout), naming the file and each filed year it does not reach. A fetcher of your own hands each file it writes under the request's `inputs` to `request.shared_write(path)` for that note (docs: `src/taxjson/lib/fetchers.py`); one that does not says nothing of the shared folder. A `tjs fetch --dry-run` writes nothing, so it says no note; its "would add" and "would write" lines name the shared folder (", in the exports folder every year's project shares: ../inputs/<account>/<file>").

A Questrade BRW row naming JOURNAL with units whose words are not "<NAME> JOURNAL POSITION TO|FROM <CUR>" gets an ATTENTION on the console and in the account's `.sum` (TJ-5904): it is booked as before, a transfer leg of its own line, and no figure moves. Check that the export holds the journal's other leg (re-export the day), or book the move in a `.tt` file; when it does hold it, `tjs run` joins the two lines by their transfer journal and says so.

An account's holdings and its `[[distributions]]` record-date count now
count each of two splits of one security within a week that only another
taxable account of the pool reports, in Canada and the US (TJ-6100): a split
that keeps its ticker is one event by its ratio too, as the engines take it.
Two accounts holding 10 ZZQ.TO, one reporting a 1-for-2 reverse split on
2025-02-03 and a 2-for-1 split on 2025-02-04, 1.00 a share on 2025-06-30:
the other account's ADJUST, 5.00, becomes 10.00, its holding 5 at 53.75
becomes 10 at 110.00 and the first account's 10 at 107.50 becomes 10 at
110.00 (the pool's 215.00 becomes 220.00; `tjs list`, `tjs list --date` and
`tjs roc` follow). A sale after the record date moves its gain by the sold
shares' part of the change (the other account selling 10 of the pool's 20:
2.50 of the 5.00). In a US project, the same books in ZZQ: the other
account's ADJUST, 5.00, becomes 10.00 and its lots, 10 at 105.00, become 10
at 110.00 (a sale of them carries all of it). Run `tjs run`.

`tjs list --date` now counts a stock dividend posted on a short as the run
booked it, as `tjs list` does (TJ-6103): 60 at 264.00 on a date after a
covered short's row becomes 50 at 220.00, and a short that received the row
while open shows 110 short at 500.00 where it showed 90 at 409.09. The books
do not change: the figure needs no `tjs run`, though `tjs list --date` asks
for one where the books in `work/` were built by another taxjson, as after
any upgrade.

### v4.0.2

After upgrading (as after any upgrade or `tjs use`), the views over books the
earlier taxjson built warn "the books in work/ were built by another taxjson"
until the next full `tjs run`, and `tjs checklist --run` reports its run-clean
step as needing attention (exit 1). Figures, the views' exit codes and `--json`
are unchanged: run `tjs run` once with the new release.

Questrade: a row that carries cash but no quantity, under an action taxjson
does not book, is now UNBOOKED: `tjs run` shows it and `tjs run --strict` stops
on it. No figure moves; enter what the row is in a `.tt` file.

`tjs carryover` and `tjs close-year` now stop (exit 2) when the base book of an
account holding a `[[capital_gains_dividends]]` payment is missing, where they
left its box 18 gains out of the year's net; `tjs run` rebuilds it.

### v4.0.1

`tjs checklist --run` now accepts a quiet January when each checked account
has valid books and RBC export evidence covering all of January. Explicit
range bounds and account identities still apply; tax figures do not change.

Re-run `tjs reconcile-slips` for Canadian sales with a net commission rebate:
the computed gross now follows Schedule 3. Sub-cent mismatches show the
unrounded amounts; the comparison's precision is unchanged.

Re-run `tjs run` on RBC books to fill a fractional cash-in-lieu sale's gross
proceeds (previously zero) and remove false warrant-exercise rename advice.
The sale's net proceeds and computed gain do not change; that row's id
does. `tjs tips` can now
include a known US issuer on a Canadian listing in a TFSA.

For `tjs compare-versions` under an older selected release, upgrade the
manager and refresh launchers with `tjs default vX.Y.Z` for your chosen
installed default (or install an existing release). The command now always
runs in the manager, whatever `TAXJSON_VERSION` or `tjs use` selects, and
is refused when another command follows it on the line.

### v4.0.0

New commands, nothing to do for a project: several releases installed
at once (`tjs install`, `tjs versions`, `tjs use`, `tjs default`, `tjs
uninstall`, `TAXJSON_VERSION=vX.Y.Z tjs ...`) and `tjs compare-versions`;
[Switching versions](#switching-versions) above.

**The installer installs copies, and `tjs upgrade` upgrades.** What
changes for a machine that has taxjson:

- **Upgrade with `tjs upgrade`** ([How to upgrade](#how-to-upgrade)):
  the newer release is built beside the one in use and made the
  default; the old one stays until `tjs uninstall` removes it. The
  installer line does the same.
- **An install made by an older installer is converted once**, by its
  first `tjs upgrade` or run of the new installer line: its release is
  built as a copy under `~/.local/share/taxjson-versions` and the
  launchers replace the links in `~/.local/bin`. The folder
  `~/.local/share/taxjson` is **left, untouched**; `tjs versions`
  shows it until you remove it with `tjs uninstall --older-install`
  (it checks that the folder is an install of taxjson, shows what is
  in it, then asks; an install that was on the `dev` channel is on a
  branch, as a development clone is, and is left to you to remove by
  hand; `--yes` skips the question only, and not where the folder
  holds commits of its own, a stash, a git operation under way, a
  linked work tree, or something that could not be looked at: that is
  answered on a terminal). An older install
  whose `.git` is gone or cannot be read is not converted by a channel
  (the release it is on is not known): `tjs upgrade vX.Y.Z` names the
  release. An older install that is a checkout of another repository
  (the same release names on other commits) is read by its own tags
  too: no channel takes it below its release, said (where the folder's
  repository has no such release, the older folder is the way back: no
  copy of it can be built); `tjs uninstall
  --older-install` does not remove such a folder (by hand). What to do: nothing; to
  have the disk space back, that command.
- **`tjs deploy` is retired**: it refuses and names `tjs upgrade
  vX.Y.Z` (that release now, the channel kept).
- **The `dev` channel is gone, and a version is no longer remembered as
  a channel.** `--channel dev` is refused (`latest` is the newest
  release; the main branch is a git clone). A remembered `dev` becomes
  `latest` and a remembered pin (`vX.Y.Z`) becomes `stable`, each said
  before anything is built: after a pin, the next upgrade goes to the
  stable release when it is newer. One release, once: `tjs upgrade
  vX.Y.Z`.
- **`TAXJSON_REMEMBER_CHANNEL` is not read any more** (said when set);
  `TAXJSON_DIR` only names where an older install is looked for.
- **A missing wheel of an extra stops a new install** where the old
  installer fell back to the core with warnings: "No wheel of ... of
  the extras [fx] ...". To install without the extra, said:
  `TAXJSON_EXTRAS= bash -c "$(curl -fsSL https://taxjson.com/install.sh)"`
  (or `TAXJSON_EXTRAS= tjs upgrade`).
- **Extras, the fetch plugin and the Python are fixed when a copy is
  built.** `--without-fetch` on a re-run no longer removes the plugin
  from the release in use, and `TAXJSON_EXTRAS=fx,xlsx` on a re-run no
  longer adds an extra to it: one line says the installed release
  keeps what it was built with. `tjs install vX.Y.Z --rebuild` builds
  it again with what you give; the next upgrade keeps the default's
  options.
- **git 2.20 or newer is needed for every install and upgrade** (the
  first git that refuses to move a tag it has), and a `ps` that knows
  `-o lstart=` (procps, the BSD ps of macOS).
- **`tjs channels`** reads the versions folder's mirror of the
  repository where there is no development checkout; "this box" is the
  default copy.
- **A versions folder belongs to one repository.** A run with
  `TAXJSON_REPO` naming another is refused (it used to be refused only
  while the mirror was there); the text names the two ways on.
- **The installer runs as a file.** The install line's wrapper on
  taxjson.com used to hand the whole installer to `bash` as one
  argument (131,072 bytes at most on Linux), so the installer had to
  stay small; the wrapper now writes it to a private temporary folder
  and runs it from there, as `tjs upgrade` does. Nothing to do.

Two more changes to the installer:

- **It starts every Python isolated** (`python -I`): neither the folder
  the installer is typed in, nor `PYTHONPATH`, `PYTHONHOME` or your
  user site-packages is read while it builds the virtualenv and runs
  pip. A file named `venv.py`, `ensurepip.py` or a `pip` folder in the
  folder you typed the installer in used to be imported. What to do:
  nothing, unless the interpreter you name needs `PYTHONHOME` to start:
  the installer says "does not start isolated"; name another with
  `TAXJSON_PYTHON`.
- **It clears git's repository variables** (`GIT_DIR`, `GIT_WORK_TREE`,
  `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_NAMESPACE` and the
  like): typed from a git hook or an alias, the installer acts on its
  own checkout, never on the repository those name. Your git
  configuration is read as before, the one given in the environment
  included (`GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`).


### v3.3.0

US projects for 2025 onward stop when Coinbase and Kraken exports share one configured
taxable crypto account, even when their transfers pair. Put each custodian's exports
in its own account and keep both transfer legs. Earlier results could have used a lot
held at the other custodian. Rerun and review basis, gains and retained acquisition dates.

US wash calculations now use known intraday split and merger order when converting
replacement quantities. A missing or equal time that changes those quantities stops
for actual timing evidence or manual review; do not invent times. Review loss denials
and replacement basis in affected and subsequent years. Interleaved or future custody
moves with unresolved account-specific conversion quantities also require review.

US stock-short wash windows use recorded closing delivery, except when the delivered
shares were already owned at short entry: that exception uses the entry date and can
match intervening stock purchases. Section 1233 holding-period restarts also wait for
closing delivery, subject to acquisition-order quantity limits and earlier disposal.
A cash cover's settlement date stands for delivery; a direct stock move uses its move
date. Where those dates differ from actual delivery, reconcile the evidence manually.
Rerun affected years and check Form 8949 adjustments, holding-period character and
year-end lots; use `tjs check-filed` to compare already-filed figures.

The ordinary dividend-compensation 45-day test still stops counting at the covering
purchase: its contractual obligation suspends the count under section 263(h)(4).
Later settlement alone does not remove capitalization. Broader suspension cases and
extraordinary dividends remain unsupported as described in the tax rules.

### v3.2.0

#### US tax corrections and ambiguous option deliveries

US partial-lot losses no longer wash against retained shares of the same original
purchase. Unknown-time or equal-time losses across accounts compete by original acquisition order;
merger replacement quantities follow each acquisition's own security history. Review
allowed losses, replacement basis and holding periods, including subsequent years.
Competing losses with mixed known and unknown times and an actual wash denial now
stop until actual execution evidence or manual review resolves their order.

US Coinbase coin-for-coin conversions from 2025 deduct stated cash fees from disposed
proceeds, leaving acquired basis at pre-fee fair value. Rerun affected years from the
original export and review current gains and future basis.

US projects for 2025 or later stop on unmatched external `self` crypto sends, including
older withdrawals in imported history. Add the receiving crypto account and its matching
transfer-in record. Unconfigured external-wallet inventory is not supported automatically.

Rerun affected years after upgrading and compare filed figures with `tjs check-filed`.
A US wash adjustment to a replacement disposed of in an earlier year now stays in that
year even when it is locked. The filed snapshot remains untouched and the gains JSON
shows a comparison under `prior_year_wash_review`; the run no longer creates a later-year
`-wash-basis` loss. Review both years and any carryover affected by the previous treatment.

A tax-free spin-off includes entitled parent lots already sold before payment when the
ex-date or an unambiguous count identifies them. Their sale basis and the child lots'
basis and holding periods can change. Sold lots with wash adjustments or unknown basis
require manual reconciliation; due-bill ambiguity remains explicit.

Options on a declared nondealer security future now respect `SECFUT` in filing and wash
matching. Paid dividend compensation remains capitalized when previously held shares
close a short within the supported capitalization period. Review gains, replacement
basis and the division between Form 8949 and Form 6781.

In both countries, competing plain option-delivery candidates across an opening snapshot
now stop the run. Mark the actual share delivery `ASSIGN`; its premium belongs in the
snapshot's stated basis only when that delivery preceded the snapshot.

### v3.1.0

#### Transfer matching, untimed exports and broker CLOSE evidence

Re-run affected projects with `tjs run`, then check `tjs sum`, `tjs list` and
`tjs sanity`. For a filed year, `tjs check-filed` shows any changed figures.

- Crypto exports with competing split or combined transfers can produce different
  pairings and fewer inferred network fees (TJ-5484). If matching stops because
  too many groups compete, `tjs crypto-sends --details` still lists send IDs and
  decisions. Correct the evidence or classify a known non-transfer with `--set`
  and `--unpair`; `--write` and the run stay blocked until matching succeeds.
  The manifest cannot choose an arbitrary transfer pair by hand. The search is exact
  and bounded (a few seconds at most per coin): it stops only on dozens of
  interchangeable transfers within a few days.
- RBC option days spread across exports receive one shared OPEN/CLOSE order
  (TJ-5364). Copies retain identical IDs; repeated fills remain distinct.
  Gains, open contracts and missing-history warnings can change.
- A new same-day stock-order warning means the export has no trade times and
  another reading changes figures, or the bounded check could not verify it
  (TJ-5350). Verify the broker's order and supply timed transactions. The check
  keeps the actual book's order; silence is not proof of the real order. Each day
  has its own budget of orders, and a day replays only the rows tied to its
  security when those rows alone give the book's figures for it. Days past the
  check's work limit are named in one closing line and are not checked.
- US CLOSE rows no longer create unintended positions when history is missing
  (TJ-5369). Unbacked units are excluded from numeric totals and marked for manual
  reporting. Add the missing history and re-run. Re-convert older `.tt` exports
  from the original broker source to retain OPEN/CLOSE and no-clock evidence
  (TJ-5476); old `.tt` files cannot recover evidence they omitted. Readiness
  counts a manual cover once, while separate unknown-cost sales still need review.
  Export-coverage warnings no longer treat an unbacked CLOSE as a new holding;
  genuine open positions at an export's boundary still require complete exports.
- A split recorded in a sheltered account follows the same scope in the US main
  engine and stock-dividend/wash scans (TJ-5480). Taxable lot quantities, wash
  adjustments and dividends on shorts can change.

Canadian crypto gift calculations have not changed (TJ-5475). Output now states
the existing limitation: fair-market-value gifts to a non-spouse recipient.
The gift command cannot model spouse/common-law-partner rollover or elections.

A US own-account transfer also contributes only the quantities the engine accepts
to later CLOSE and stock-dividend checks. Requests larger than available lots cannot
back a later CLOSE. An isolated incoming unknown-basis holding stays separate from
an existing short, so a partial cover does not discard an entitled stock dividend.
Recheck holdings and manual-reporting rows after rerunning these cases.

#### US short-sale terms and later holding periods can change

Re-run US projects with a short position alongside the same security in another
own taxable account (TJ-3450). The engine now reads all supplied own taxable lots
for the section 1233 term overrides and quantity limits, and restarts the affected
young lots' holding periods. Form 8949's short-/long-term categories and later
sales of those lots can change. Splits and own lot moves preserve the allocations;
a wash holding-period carry cannot move the date before the statutory restart.
Check `tjs form-export` and, for a filed year, `tjs check-filed`. The spouse and
other special-case limits are listed in docs/limits.md.

#### Canadian merger replacements and separately exported IB income

Re-run Canadian books with an elected share exchange near a loss (TJ-4992).
Received shares now enter the superficial-loss test using their actual quantities
and holder. Gains, denied amounts and later ACB can change; pure renames and splits
do not create acquisitions. Check `tjs wash-sales --explain`, `tjs audit` and
`tjs check-filed`. Review any old manual sale/purchase workaround before restoring
its elected event, so the same exchange is not booked twice.

Re-run IB accounts whose income and trades were downloaded separately (TJ-5200).
With agreeing bracketing snapshots and continuous activity, a return of capital
can move to the proven held listing, reducing its cost instead of creating a gain
on an empty listing. Incomplete or inconsistent history keeps the existing
Undated listing attention (the remaining scope of TJ-5011).

#### A US stock dividend after a split follows the actual short position

Re-run `tjs run` for a US project with a split or ticker change between a short sale
and a stock dividend (TJ-5477). The check for a short covered before the dividend now
follows the split's changed quantities. It previously could treat a partial cover as
a full cover and discard the dividend obligation; the later cover then left shares
held that the account did not own. Gains, remaining holdings and the warning asking
for `delivered_cost` can change. Check `tjs sum`, `tjs list` and `tjs form-export`
against the broker's statement. For a filed year, use `tjs check-filed` to see any
changed figures. This corrects the existing US-STKDIV-06 computation.

#### A cash declaration keeps matching when a newer export adds broker IDs

Re-run `tjs run`, then `tjs fx-cash --ledger v2` (TJ-5478). An existing
`CASHMOVE ... row=FILE:LINE` may name the ID-less copy in an older export even when
the newer export's identified copy is kept. Adding that identical export no longer
makes the old source unknown or the ledger NOT COMPUTED. Keep the declaration if
it still describes that row. An ID-less row alongside an identified row of the same
content in one file remains a separate event; a formerly missing cash move can change the
balance or require its own declaration. Check the ledger's reconciliation and any
remaining undeclared moves.

### v3.0.0

#### A written option's premium is gross on Schedule 3, the write's commission an outlay, under every premium timing (Canada)

Re-run `tjs run`. No gain and no ACB moves. One convention on the form (backlog TJ-5381,
TJ-5460): a written option's premium is shown as received, gross, and the write's commission
and fee among the outlays, wherever its disposition lands. One exception, as before: a call
assigned into a short of the shares (none held, or the part of the delivery past the shares
held) stays netted in that short sale's proceeds, as a short sale's opening commission does.

**A call you wrote that was assigned.** The sale of the shares it delivered now shows the
premium received in its proceeds and the write's commission among its outlays, as a written
option's own row on line 15199 shows them. The sale's proceeds and outlays each rise by the
write's commission (and by a fee the broker charged on the option's assignment row, if any), under
every premium timing: the premium taxed when written, a write of the year before amended under
s.49(4), or the premium deferred to the assignment. A partial assignment takes its contracts'
share of the write's commission, several writes assigned into one sale add theirs, and a USD
write's commission is converted at the write's rate, as its premium is (`tjs gains-cra` notes
that a USD sale's FX check is off by the premium at the write's rate). A written put assigned
is unchanged: its premium net of its commission lowers the shares' ACB, which is the ACB the
gross premium gives with the commission added to the cost.

**Close timing: a write bought back or expired.** Under `option_premium_timing = "close"` (and
a transition contract under grant timing, written before `option_grant_timing_since`), the row
on line 15199 of a written option bought back or expired now shows the premium received as its
proceeds and the write's commission and fee as its outlays, the buy-back's cost (its own
commission in it) as the ACB, as grant timing shows the write and its buy-back. Its proceeds
and outlays each rise by the write's commission; a write for a net debit (a commission above
its premium) shows its premium as proceeds and the commission as an outlay, where it showed no
proceeds and the debit as an outlay (`tjs gains-cra` gives a USD one the write's rate, where it
said nothing was received). Line 15199 and its outlays are the same under either timing now.

The values move, no key in a `--json` view: lines 13199 and 15199's proceeds and lines 13200
and 15300's outlays and total cost in `tjs sum`'s FOR THE RETURN rows and `tjs sum --json`
(`filing.lines`, `filing.accounts`, `filing.totals`); `tjs form-export` and its `--json`
(`rows[].proceeds`, `rows[].outlays`, `lines`, `totals.proceeds_13199`,
`totals.proceeds_15199`, `totals.proceeds_all`); `tjs gains-cra` and its `--json` (the rows,
tables and totals, a USD row's `native_proceeds`, and a note kind `assigned_premium_fx`);
`tjs gains-base`'s proceeds, outlays and total cost; and `tjs reconcile-slips`, whose computed
gross adds the write's commission as `tjs form-export` does (backlog TJ-5462): an assigned
call's shares with the premium gross, and a close-timing write's premium gross, so a slip that reports them
gross now reads OK, and one that reports the shares at the strike alone is off by the
premium received, not by the net premium. The `tjs sum --details` and `tjs form-export
--details` notes say a written option's premium is shown gross. The books keep every row's
`commission` and `fee` its own, as before; `work/<account>_gains*.json` gains one key,
`write_outlay` (the write's commission and fee, on an assigned call's share sale and on a
close-timing write's buy-back or expiry), which Schedule 3 adds. Unchanged: the rows'
`commission`, `fee`, `proceeds`, `cost` and `gain`, `reports/<account>.sum` (its fee
averages too), `reports/fees.rpt` and `tjs fees` (the fees paid, from the trades), `tjs
option-yield`, `tjs option-boundary`, `tjs stats`, `tjs win-rates`, the traces
(`taxjson-explain`) and `tjs handoff`. A year closed before the upgrade with such a sale or
close: `tjs check-filed` (and the year's `tjs run`) reports line 13199 or 15199 drifted by the
writes' commissions, its gain line unchanged; the message offers the two ways to clear it:
amend the return, or refresh the lock with `tjs close-year --force` (with `[settings].year`
the closed year).

#### A window outside the tax year sees a registered account's purchase

Nothing to do: no filing figure moves. A view over a window that reaches outside the tax
year (`tjs stats all`, `stats 2y`, another year, `--all-history`, and `win-rates`,
`winners`, `losers`, `ccd-sum`, `leaps`, `leaps-sum` over one) now denies a loss that a
registered account's purchase makes superficial (Canada) or a wash sale (US: an IRA's
purchase), in any year, as the tax year's filing file does. Where a registered account
bought a security in the 30 days before or after a sale of it at a loss, these move:
`denied_total`, `denied_count` and the "Denied by the superficial-loss rule (NOT subtracted
above)" line of `tjs stats` and `tjs win-rates`, and the sale's GAIN and DENIED in
`tjs winners`, `tjs losers` and the others (and, where a taxable purchase in the same window
took part of that denial into its cost, the cost of its later sale). On the demo,
`tjs stats all margin --json` gives `denied_total` 394.2 and `denied_count` 1, as
`tjs stats margin --json` does, where it gave 0.0 and 0. The note under such a view now says
"a purchase in any of your taxable or registered accounts is checked, in every year", and
names the accounts whose sales no rule reaches (a registered account, a US crypto account);
a view of those alone says "no superficial-loss / wash-sale rule applies to these accounts'
sales". The `basis` label changes with it: the next entry.

#### A `--json` value (v3.0.0): `basis` says what the superficial-loss / wash-sale rule checked

A script that reads the value needs the new strings. No figure moves. Run `tjs run` once
with this taxjson: books an older taxjson built carry no record of what was checked, and
until a run writes one a lone Canadian crypto account still reads "pre-wash" (the second
case below). The `basis` a view names (`--json`'s `basis`, the text header's `basis:`) says
what was checked. For the tax year's files, what the run recorded (every `tjs run` writes
it: `work/.deps/run.json`'s `loss_checks`). For a window outside the tax year, what the
view's own full-history build read: the views build those books each time, from whatever
books work/ holds, so no run can speak for them. "wash-adjusted" when every account of the
view that the rule reaches was checked completely, by the run's pass across accounts, by a
full-history build that read all the rule needs, or by the account's own pass where that
is the whole check; "pre-wash" otherwise: an account no pass has checked (a project never run in full, an
account first built by `tjs run --account`, one waiting on elections, one added to
taxjson.toml or retyped there since the run, an export put in a registered account's folder
since), or only accounts no rule reaches (a registered account alone, a US crypto account).
After `tjs run --account`, or an edit of taxjson.toml, an earlier full run's wash-adjusted
file is still the one served, with the warning that it is stale, and keeps "wash-adjusted"
until a full `tjs run`; an account's own pass keeps it while the registered and crypto
accounts are the ones the run saw.

With no record of a run (an older taxjson's books, a first run that failed, a damaged or
deleted `work/.deps/run.json`), a tax-year file is judged by the file served: an account's
`work/<account>_gains_wash.json` is the file a pass across accounts wrote ("wash-adjusted",
as before), a plain `_gains.json` is "pre-wash". The first `tjs run --account` after an
older taxjson's full run keeps "wash-adjusted" for the files that pass wrote. A run that
stops after its passes (a `--strict` exit, a report that fails) still records what they
checked.

A full-history view is "wash-adjusted, full history" when its build read every book the
rule needs: every taxable account of the same kind (crypto with crypto) that has inputs or
books, computed together, and, when a registered account has inputs, the registered
accounts' book (`work/sheltered_base.json`) holding every one of them (and, when the run
booked an in-kind contribution to a registered plan, a book no older than that booking: a
`tjs run --account` of the taxable account books it without marking the book). So it can say
"wash-adjusted, full history" where the tax year's view says "pre-wash": after `tjs run
--account margin` and `tjs run --account rrsp`, no pass across accounts has run for the tax
year, while the full-history build reads the one taxable account with the registered book,
which is the whole check. "pre-wash, full history" means the build read only part of what
the rule needs (another taxable account not built or not blended yet, a registered account
with inputs and no book): its rows may still carry the denials that part found, they are
not the complete result (a `tjs run --account` says itself that the check across accounts
was skipped); a full `tjs run` gives the checked figures. It also covers a view of only accounts no rule
reaches.

It moves in three cases:

- A view over a window that reaches outside the tax year (`tjs winners`, `losers`, `ccd-sum`,
  `leaps` and `leaps-sum` over `all`, `2y`, another year or `--all-history`) gave `"basis":
  "denials among taxable accounts, full history"` for any accounts. It now gives `"basis":
  "wash-adjusted, full history"` where the build read every book the rule needs (after a
  full `tjs run`, every taxable account), and `"basis": "pre-wash, full history"` for
  accounts no rule reaches or a build that read part of those books. The full-history books now check a registered account's purchase too
  (the entry above), so a checked account's denials are the filing file's over every year;
  the old words left that purchase out, and named denials over accounts that have none
  (backlog TJ-5441, TJ-5471). On the demo: `tjs losers all margin --json` and `tjs losers
  all rrsp --json`. `tjs leaps` and `tjs leaps-sum` over such a window with no LEAPS
  contract at all gave the tax year's label; now the window's (TJ-5474).
- A Canadian project whose one taxable crypto account has no registered account with
  inputs beside it: that account's views said `"basis": "pre-wash"` over the losses the
  superficial-loss rule denied in its books (its own pass is the whole check, so the run
  writes no wash-adjusted file for it). They now say `"wash-adjusted"` (`"wash-adjusted,
  full history"` over a window outside the tax year): `tjs sum`, `gains-base`,
  `wash-sales`, `winners`, `losers`, `ccd-sum`, `leaps`, `leaps-sum`, `shares`, `list`,
  `sanity` and `harvest` (TJ-5473; the symptom TJ-0452 fixed for the full-history views).
- A US crypto account whose coins moved between accounts (its books blended with the other
  crypto account's): `"wash-adjusted"` becomes `"pre-wash"`, as no wash-sale rule reaches
  crypto.

`tjs close-year`'s lock (`filed/<year>.json`'s `basis`) and each account's
`work/<account>_report.json` keep the files' own label: it says which files were read.

#### A trade the broker marks CLOSE never opens a position (Canada)

Re-run `tjs run`. A row the broker marks as closing (IB's Trades code `C`; RBC's `… CLOSE
CONTRACT`, and `COVER SHORT.` on a share purchase) no longer opens a position in the Canadian
books. The units the account's own position backs close it; the rest closed a position opened
before your files, and are reported by hand (`tjs form-export`, MANUAL REPORTING), out of
`tjs sum`, adding no long, no short and no written contract, as the `.tt` line `OPENING <date>
<SYMBOL> <qty> cost=unknown` books them. Every tool now reads such a row the same way.

Figures move only where the last run said one of these. In an account's `reports/<account>.sum`:
"booked as a NEW long option" or "booked as a NEW written option". On the console: "the broker
codes the sale … CLOSING (IB code C), but the data holds no position to close", or "N buy(s)
the broker codes as closing a short your files do not hold" ("cover of a short opened before
your files, booked as a new long"). Or the "Marked cover" Warning. For each:

- **A marked sale with nothing held** (an option sold to close, shares sold coded `C`): an
  option's premium was a gain of the year (a write, under grant timing) and leaves `tjs sum`;
  a share sale was an open short in no total, and a later purchase "covered" it at that
  purchase's cost. The sale's proceeds are now listed for manual reporting, no written
  contract or short stays in `tjs list`, and a later purchase is a purchase.
- **A marked purchase with nothing written or short** (an option bought to close, a share
  cover): the totals leave it out as before, and it is now listed for manual reporting. The
  long it left goes: from `tjs list` and the holdings report, from `tjs t1135`'s cost, and
  from the cost of every later sale of that security (shares: the average cost; options: a
  later write of the series is a write again, where it was read as the sale of that long, and
  the long's "still open past expiry" Warning goes).
- **A row that closes more than the account holds**: the units held close as before; the rest
  are reported by hand (it was a short, or a long, of the rest).
- **A sale or purchase coded `C;O` whose order began with nothing to close** (IB): reported
  by hand whole, where the books opened a short (or a long) of all of it.
- **A purchase with no mark that was read as the cover, then the broker's marked cover**
  (the "Marked cover" Warning): the marked purchase's units past the short are reported by
  hand, where they were a long purchase; a later sale then finds no long. Remove the row
  that is wrong, as the Warning says.
- **An RBC same-day write and its buy-back that no export covers to the expiry**: the day is
  now put in the broker's open/close order too (the entry below said nothing moved). The gain
  before rounding is the same; the count of dispositions, a rounding cent and `tjs t1135`'s
  maximum cost can move, as below. The run says a Warning naming the export to add.

**Another account's sales can move too.** Shares, and contracts you bought, are one pool
across your taxable accounts (the average cost is per security, not per account). A marked
sale with nothing held shows units were held before your files, so they were in that pool at a
cost the files do not give: until the position is fully sold, every sale of that security in
any taxable account is reported by hand, and a position still held lists `+?` beside its known
cost, as an `OPENING … cost=unknown` line leaves them. The Warning says which rows the broker
marks and which only shared the pool, and names the close behind them. A contract you wrote
is its own account's: another account's write and buy-back stay in the totals.

**A superficial loss can move.** A marked purchase no longer adds a long, so it is no
replacement purchase: a loss that was denied because of it is now allowed (and the other way
for a sale that no longer opens a short).

`tjs find-missing-history` names what to add; with the missing purchase, short sale or write
in the files, the trade is back in the totals.

Also:

- **An expiry or assignment row past the account's written contracts** that the broker marks
  closing: the contracts written expire as before; the rest are reported by hand at 0.00
  (the engine set them aside with a "more assignments than writes" Warning).
- `tjs run --strict` now stops (exit 1) on any such row of the tax year: an option either
  way, a share cover. It already stopped on a share sale. `tjs run` exits 0 as before.
- The run no longer offers `tjs find-missing-history --write-missing-history` for a marked
  close, and that command writes no `OPENING … cost=unknown` line where the account's own
  position backs a part of the close: the line would put the documented units at an unknown
  cost too. Add the older rows, or a purchase line with its cost (`--write-purchases`).
- `tjs stats` and `tjs win-rates` count a row reported by hand once.
- `tjs sum --json` and `tjs form-export --json`: `readiness.complete` is false where it was
  true for an option (kind `unknown-cost` for a sale, `unbacked-cover` for a purchase, each row in one); a share
  cover dated before the tax year is no longer an issue of this year. The gains files gain
  `manual_reporting_required` rows (their `unknown_cost_from` names the row's own date and
  units, with `"marked_close": true`) and the key `unbacked_close_openings`; rows carry
  `"no_clock": "file"` on an RBC option trade. No key is removed.
- `tjs find-missing-history`: the same tables, exit 0. The covers table's Cost is the unbacked
  units' share of the row (it showed the whole row beside a part close), a later documented
  close is no longer listed as a second cover, and for a contract it names the line to add,
  `OPENING <date> <SYMBOL> -<qty> cost=unknown`, which is now read (it was refused).
- `tjs option-boundary`: a marked sale with nothing bought is no `broker-closing` row.
- A project where an `OPENING … cost=unknown` line, or the missing rows, already answer the
  close is unchanged.
- `tjs list --json`: a row of unknown cost carries `unknown_cost_from` where a marked close is
  behind it.
- A US project's figures are unchanged: the US books go by position, not by the broker's
  mark. An RBC same-day pair that no export proves keeps the file's order there (a Canadian
  project puts it in open/close order), and a purchase the broker marks closing is still
  booked as a new long, with the Warnings it had.
#### Breaking (v3.0.0): the command `elect` is `tjs elections`, manifest.json is elections.json

No figure moves. What the next release asks of you:

- **The command:** `tjs elections` takes what the command `elect` took (an account, `--set`,
  `--hint`, `--redo`, `--reset`, `--event`, `--pending`, `--json`, `--details`). The old name is
  no alias: it is refused, exit 2, "tjs elect was renamed: tjs elections", with your command line
  under the new name on the next line, ready to copy (`tjs help elect` and a chained `-- elect`
  too). Change scripts and notes that run it.
- **The file:** an account's elections are `inputs/<account>/elections.json` (its lock
  `.elections.json.lock`), not `inputs/<account>/manifest.json`. Every writer writes the new
  name, but in a year filed before the rename: `tjs elections --set` there writes its frozen
  `manifest.json`, the name the year was filed under. A manifest.json in an open year's inputs
  (the project's `inputs/<account>/`, or the shared `inputs_dir` folder of a year-folders
  project), or a `work/<account>_manifest.json` (an older layout still, read until now when the
  account had no elections file of its own), stops `tjs run` and every other command that reads
  the project, exit 2, naming the file and `tjs migrate`; an account folder holding both names
  is refused naming each, a filed year's too.
- **What to run:** `tjs migrate --dry-run`, then `tjs migrate`, from any folder of the project:
  from the folder holding the year folders or from any year folder (a filed one too) it renames
  the shared inputs folder's file and every open year's; in a one-folder project, its own. A
  `work/<account>_manifest.json` moves into `inputs/<account>/`. A manifest.json beside an
  elections.json of the same bytes is renamed manifest.json.migrated; of other bytes, or with
  one of the two unreadable, or a folder named manifest.json, migrate writes nothing and names
  each (`--dry-run` shows the whole plan with them marked): keep the one that holds your
  elections, delete the other, run it again. `tjs migrate --to-years` renames it first. Commit
  the rename.
- **The version:** `requires_taxjson = ">=3.0.0"` is written by `tjs init`, by `tjs migrate`
  in each project holding an elections.json (renamed or there before; a tobase.map merge alone
  keeps its own release), and by every save of an elections.json in each project reading it
  (`tjs elections --set` / `--redo` / `--reset`, the run's prompt and auto-elections,
  taxjson-corp-actions; a note names the taxjson.toml), and by `tjs new-year`, `tjs
  unclose-year` and `tjs align --write` for a year whose inputs folder holds one, so an older
  taxjson refuses the
  project instead of reading no elections and booking a sheltered account's event by the zero
  default. A year frozen with its manifest.json is not raised (docs/settings.md); a filed
  year's raise is recorded in its lock (`tjs check-filed` explains it, not a changed input). A
  raise outside a run (migrate, unclose-year) changes taxjson.toml: the next report command asks
  for `tjs run` first.
- **Filed years are not touched:** a filed year's frozen copy keeps the name it was frozen
  with, and its run, `tjs check-filed` and its lock's input digests read it under that name. A
  frozen manifest.json and the shared elections.json are one file: renaming the shared one
  reports no changed input, no late election and no `shared_exports_changed` in `tjs years
  --json`; an election saved later in the shared elections.json is still reported against the
  frozen copy. To amend such a year, correct its manifest.json (check-filed and `tjs elections
  --set` name that file); an elections.json put in beside it is refused.
- **`tjs years`:** a year whose elections are still under the old name shows that, with "run
  `tjs migrate`", as its problem (`--json`: `problem`), and no changed input.
- **`--json`:** the documents' schema names follow the command: `elections` (was `elect`,
  `schema_version` 1, unchanged) and `elections --pending` (was `elect --pending`): its key
  `manifest` is now `elections_file`, so its `schema_version` is 2 (docs/settings.md, the --json
  outputs). `tjs tax-logic --json` keeps its keys; the rules' titles and text say elections.json
  and `tjs elections`.
- **taxjson-corp-actions** (the tool `tjs run` runs): `--manifest` / `--manifest-shown` are
  `--elections` / `--elections-shown`.
- **Older entries** of this page and of docs/troubleshooting.md name the file manifest.json and
  the command by its old name, elect, as they were then.
#### Every project gets a `logs/` folder

The first command you run in a project after the upgrade makes `logs/` beside its `taxjson.toml`
(in a project with year folders, in the year's folder) and writes what the command showed there,
your figures included ([Command logs](commands.md#command-logs-logs)). It never leaves your
computer, but a folder you sync or back up carries it: git never commits it (it gets a
`.gitignore` of its own). `log_keep = 0` under `[settings]` turns it off; delete `logs/` then.
#### One `holdings/` beside `inputs/`, every year's positions snapshots

No figure moves, and an existing project needs nothing: a year folder whose `holdings/` is its own
keeps reading it, as before. The window below applies only in the years layout, to the value `tjs
init` and `tjs migrate` write (`holdings_dir = "../holdings"` in a year folder: the holdings folder
the year folders share). A single-folder project, and a `holdings_dir` set to any other folder (in
the project or beside it), read every snapshot there, as before, with the same output. What is
new:

- **`tjs init`'s year folders share one `holdings/`** beside `inputs/` (`holdings_dir =
  "../holdings"`); the year folder has none of its own. Each year compares the snapshots dated
  from January 1 of the year once the year before's folder reads it too (else every earlier one,
  the oldest year's opening positions), through January 15 of the next once the next year's
  folder reads it too (else every later one), and an undated one: a snapshot of January 1-15 is
  compared by both years. `tjs sanity` names the others in one note, with the command that compares one (`tjs
  sanity ACCOUNT=FILE`). `tjs migrate --to-years` lays a project out the same way (a single
  folder that compared snapshots of several years compares the window from then on).
- **`tjs close-year` copies the snapshots the year compares** at that moment into its own `holdings/` and comments
  `holdings_dir` out under a note of its own, as it freezes `inputs_dir`; `tjs new-year` names
  `../holdings` again; `tjs unclose-year` takes it back.
- **`tjs fetch --positions` into a shared folder** writes `<account>_live_holdings_<year>.toml`
  (the year of today's snapshot), not `<account>_live_holdings.toml`.

To share the snapshots of a project made before this release, in the folder holding the years:
`tjs migrate --shared-holdings` shows the plan, writing nothing; `tjs migrate --shared-holdings
--write` does it (each open year's `holdings/` moved into `holdings/` at the top, one copy of a
file two years hold, the accounts' `holdings = [...]` paths pointed at the moved files,
`holdings_dir = "../holdings"` set; a filed year keeps its own; one account's undated or same-day
snapshots of two years, or an undated one beside a dated one with no broker account named, stop
it, with nothing written: give each its `[meta] as_of`). By hand, the same two steps for each open year: move the files of
`2025/holdings/` into `holdings/` beside `inputs/` (renaming one whose name another year's file
has), then add `holdings_dir = "../holdings"` under `[settings]` in `2025/taxjson.toml` (a
snapshot left in `2025/holdings/` is read by nothing: `tjs sanity` warns). An older taxjson
reading such a project compares every snapshot in the shared folder.

#### `tjs technicals`: ATR% in the default table

The default text table gains ATR% after RSI (Wilder's ATR(14) as a % of the last close, the same
figure), `--details` loses ATR14, and `--json` is unchanged (the key stays `atr14_pct`).

#### One meaning of every money column: `tjs gains-base`, `tjs gains-cra`, `tjs sum` (Canada)

No filed figure moves on a re-run. What changes, in the text:

- **`tjs gains-base`'s COST(ACB) and GAIN are now the filed figures**, `tjs sum`'s: COST(ACB) has
  a denied superficial loss taken out already and GAIN is the allowed gain. Before, COST(ACB)
  was the cost before the denial (sum's COST(ACB) + DENIED) and GAIN the gain before it, with the
  filed gain under ALLOWED: that view before the denial is gone from the text (`--json` keeps
  it, below). A row or THE RETURN with a denial shows another COST(ACB) and GAIN than the last
  release did: THE RETURN (tjs sum) is now sum's RETURN row cell for cell. TOTAL COST is added;
  DENIED is DENIED (INFO), the last column: information only, COST(ACB) is already reduced by
  it, nothing to add or subtract. A sale moved in kind to a registered plan at a loss is marked
  `†` and its denied loss is in DENIED (INFO) (next item).
- **`tjs gains-cra` always prints everything:** drop `--details` from scripts at leisure; given,
  it changes nothing but one `Info:` line on stderr (`--json` stays clean). Its text headings
  are in capitals and on up to three lines, a long Description wraps within its column, each
  currency's table gains DENIED (INFO), and ALL SALES and FOR THE RETURN take `tjs sum`'s
  columns and line labels (FOR THE RETURN's total row is RETURN, was Total); a script reading
  the text should read `--json` or `--csv` (unchanged) instead.
- **`tjs gains-cra`'s currency tables name their columns as its totals and `tjs sum` do**
  (text only): COST(ACB), OUTLAYS and GAIN, where they said ACB, COMMISSIONS and GAIN/LOSS,
  so a figure has one name in every table. The legend's first line is how every row and
  total foots (`GAIN = PROCEEDS − COST(ACB) − OUTLAYS = PROCEEDS − TOTAL COST`, with FX), its
  line mapping one name to the other ("The totals in tjs sum's columns: …") is gone, and the
  denial notes under a table and `tjs gains-cra -h` say COST(ACB) and GAIN. The `--csv`
  header (`ACB (CAD)`, `Commissions (CAD)`, `Gain/Loss (CAD)`) and the `--json` keys are
  unchanged.
- **`tjs sum`'s DENIED is DENIED (INFO)**, on two heading lines; its legend can take two lines.
- **DENIED (INFO) adds every kind of denied loss**, in `tjs sum`, `tjs gains-cra` and `tjs
  gains-base` alike: the superficial losses (deferred and for good), as DENIED did, and now an
  in-kind contribution's loss to a registered plan (s.40(2)(g)(iv), nil for good), as `tjs
  gains-cra --csv`'s Denied column always added it. So a sale has one DENIED (INFO) figure in
  every report and the CSV, and gains-cra's SUBTOTALs add to sum's. On a re-run, a project with
  such a contribution at a loss sees sum's and gains-base's DENIED (INFO) grow by that loss (a
  contribution of 100 QZK.TO bought at 10.00 and valued 600: 400.00 more on its line, its
  account and the RETURN row); information only, no filed figure moves. `tjs sum --details`
  still names the contributions' part, and gains-base no longer adds a line of its own for it
  under TOTALS. A script that reads DENIED from the text should read `--json`'s `denied_all`.
- **A column left out for the width is said:** a `! ` line under `tjs sum` (FEES, PIL) and `tjs
  gains-base` (DAYS, QTY) names it and `--json`, which has it.
- **New `--json` keys, the old ones kept:** gains-base adds `acb` (the filed COST(ACB): `cost` −
  `denied`) and `total_cost` (`acb` + `outlays`) to each row and total, `acb` and `total_cost` to
  `rows_less_return` where a cent or more apart, and `text_columns` (the text's columns, in
  order; a US project's too); `columns`, `cost`, `gain` and `allowed` keep their meanings
  (`allowed` is the text's GAIN). gains-cra adds `total_cost` to each line, its `rows_sum`, each
  table, `rows_total` and `totals`, and `short` to each line (sum's label's words). All three
  add `denied_all`, DENIED (INFO)'s figure: `tjs sum --json` on each of `filing`'s lines and
  accounts and its totals (and so `tjs estimate --json` and gains-base's `totals.filing`),
  gains-base on each row and total, gains-cra on each row, table, line, `rows_sum`, `rows_total`
  and `totals`; gains-base's `text_columns` names it for DENIED (INFO). A row's, line's or
  account's is its `denied` + `denied_contribution`; a total's adds the lines' (or the rows')
  `denied_all`, as every other column adds, so it can be a cent from the total's `denied` +
  `denied_contribution`, whose contributions total is the gains files', cut to the cent once.
  `denied` keeps its meaning (the superficial losses alone), `denied_contribution` its own,
  `engine_denied_unrounded` its own (the superficial losses' unrounded total), and the CSV is
  unchanged.
- **`tjs close-year` and `tjs years` name the lock's denied losses (Canada):** the CLOSED
  block's "Disallowed:" line is "Superficial losses:", and `tjs years`' DENIED column is
  SUPERFICIAL: the lock records the superficial losses alone, never an in-kind contribution's
  loss, which `tjs sum`'s DENIED (INFO) now adds, so the two figures can differ. The lock's
  keys and values and `tjs years --json` are unchanged; a script reading the text should read
  `--json`.
- **`tjs sum --details`' denied notes add up:** the contributions' item gives the lines' part
  (DENIED (INFO) less the superficial losses), so the two items add to DENIED (INFO), and the
  rounding note compares DENIED (INFO) with the gains files' unrounded total of every kind
  ("DENIED (INFO)'s unrounded total in the gains files (every loss denied) is …"; it was the
  superficial losses' alone, "the gains files' unrounded total denied is …").

#### Several accounts in one command (`ACCOUNT[,ACCOUNT...]`)

No figure moves on a re-run, and one account name gives what it gave, its words and its exit
code, but for the labels of the next item. A list is new: `tjs gains-base margin,crypto` (docs/
commands.md, "Several accounts").

- **One named account no longer reads as the whole return** (text only; a script reading
  these lines should read `--json`). `tjs sum margin`: `FOR THE RETURN — taxable accounts
  (margin), CAD (Schedule 3, tax year 2025)` is now `FOR ACCOUNT margin — CAD (Schedule 3, tax
  year 2025; not the whole return)` (US: `(Form 8949 → Schedule D, tax year 2025; not the whole
  return)`); with the estimate, `TAX ESTIMATE — canada/ON, rates vintage 2025` ends `, for
  account margin only`, and `Unused capital losses`, `AMT CHECK — …` and `MINIMUM TAX CARRYOVER
  (…)` end `for this account` (a list: `for these accounts`; US: the unused losses alike). `tjs
  gains-base margin` (with a return row): `TOTALS — CAD` is now `TOTALS — CAD, account margin
  (not the whole return)`, the row `THE RETURN (tjs sum)` is `tjs sum margin`, `The taxable
  rows differ from THE RETURN by` is `… from the tjs sum margin row by`, `Each line of the
  return is rounded to the cent, … on the return's GAIN)` is `Each Schedule 3 line is rounded to
  the cent, … on the tjs sum margin row's GAIN)` (US: `Each Form 8949 line …`), and `More: tjs
  gains-base --details (the return's lines)` says `(the Schedule 3 lines)`. `tjs gains-cra
  margin`: `FOR ACCOUNT margin — Schedule 3, as tjs sum margin shows it (not the whole
  return)` is now `… as tjs sum shows it for this account (not the whole return)`. With no
  ACCOUNT, and `tjs estimate`, nothing changes.
- **New `--json` keys** (no `schema_version` changes; a program that pins a key set adds them):
  - `account_names` (the accounts named, in the order given: `["margin"]`, `["margin",
    "beta"]`; null for every account), at the top of `tjs sum --json`, `tjs gains-base --json`,
    `tjs cash --json`, `tjs journals --json`, `tjs stats --json`, `tjs win-rates --json` and
    `tjs wash-radar --json`, and in the run's `reports/wash_radar_<account>.json`,
    `wash_radar_COMBINED.json` and their `exports/` copies (the accounts whose rows are shown:
    `["<account>"]` in an account's file, null in the combined one). `tjs estimate --json` has
    no such key.
  - `tjs gains-cra --json`: with an ACCOUNT, `scope` also holds `account_names` (`{"account":
    "margin", "account_names": ["margin"]}`; a list: `{"account": "margin,beta",
    "account_names": ["margin", "beta"]}`); `scope` is still null for every taxable account. A
    script comparing `scope` whole reads `scope["account"]` (or `account_names`) instead.
  - `tjs stats --json` and `tjs win-rates --json`: `sheltered_accounts`, the named accounts that
    are sheltered (`[]` when none).
  - Every `account` key keeps its value (the text given: one name, a list's names joined with
    commas; for every account null, `""` in `tjs wash-radar --json`, `"COMBINED"` in the
    combined radar file), and so do `accounts`
    (the books read) and `sheltered` (true only when every named account is sheltered). `tjs
    gains-base --json`'s `totals.filing.command` names a list as given (`tjs sum margin,beta`).
- **Exit codes that moved, for inputs refused before** (any comma token was refused first,
  "'margin,ib' is not an account name", exit 1):
  - A list that works exits 0.
  - A valid list beside another flag's usage error now reaches that error and exits with its
    code, 2, as one name does: `tjs list margin,ib --date 2024-13-01`, `tjs div-estimate
    margin,ib --months 500` (or `--date 2024-13-01`), `tjs slip-audit margin,ib --write`, `tjs
    wash-radar margin,ib --date 2024-13-01`, `tjs find-missing-history margin,ib
    --outside-year` (or `--write-purchases --write-missing-history`, or `--write-missing-history
    --outside-year --all-history`).
  - `tjs slip-audit margin,ib --template` exits 0 (the template ignores the accounts, as it
    ignores one); a name not in `[accounts]` there still exits 1.
  - `tjs win-rates` and `tjs option-yield`: a token with a comma read as a symbol at exit 0; it
    is the account list now: exit 0 with those accounts' report when every name is an account,
    exit 1 when one is not (`tjs win-rates BRK,B`: "no [accounts.BRK], [accounts.B] in
    taxjson.toml"). A token starting with a digit (`1y,margin`) is an invalid period, exit 2, as
    before.
  - Every other refusal of a comma token keeps exit 1 (an empty or repeated name, a path, a
    pipeline file's name, a name not in `[accounts]`, a listed account with no books, a list to
    a command or mode of one account), in its own words now: `tjs list 1y,margin` says "no
    [accounts.1y] in taxjson.toml …" and "A period never has a comma.". A bad comma item of
    `tjs check-tt` or `tjs sanity` keeps exit 2, and so does `tjs find-missing-history
    x.json,margin --write-missing-history` (a FILE there), as before.
- **A list whose first name starts with a digit** (an account `2fa`): a lone token that starts
  with a digit is a period, as before, so `tjs gains-base 2fa,margin` is "invalid time period"
  (exit 2); give the period first: `tjs gains-base 2025 2fa,margin` (or `tax_year`). `tjs sum`
  and `tjs gains-cra` take no period and read `2fa,margin` as given. `tjs win-rates` and `tjs
  option-yield` have no period-first form: name another account first (`tjs win-rates ytd
  margin,2fa`).
- **Commands that stay one account:** `tjs run --account`, `tjs elections`, `tjs opening`, `tjs
  check-tt --account` and the one-account modes (`tjs slip-audit --import-cra`, `tjs
  crypto-sends --set`/`--unset`/`--write`, `tjs find-missing-history --write-purchases FILE`)
  refuse a list, exit 1 (the code a comma had).
- **The stand-alone tools:** `taxjson-explain`, `taxjson-audit`, `taxjson-wash-radar` and
  `taxjson-missing-history` take `--account` once per account; one `--account X` reads as
  before.

#### RBC Direct: a same-day option write and its buy-back in the broker's open/close order

Re-run `tjs run`. Where an RBC export's file order put a day's `CLOSE CONTRACT` row of one
series before the `OPEN CONTRACT` row that backs it, the open is now read first (the run's .sum
says "note: … rows of SERIES on DATE put in the broker's open/close order (RBC writes no
time): …", naming the rows moved). On such a day each figure below can move, to what the rows
in their true order give:

- **The gains rows** are a write and its buy-back where the old reading had a long bought and
  sold (and the mirror: a long bought and sold, not a write bought back), so the count of
  dispositions can change. The gain before rounding is the same, but a Schedule 3 cell (`tjs
  sum`, `tjs form-export`) can move by a rounding cent: one disposition rounds where two did,
  or the other way round. The ACB and the total cost can move by a cent the same way. The
  false ATTENTION and `tjs option-yield`'s open contract "past expiry" go.
- **`tjs t1135`'s maximum cost** can fall or rise by that option's cost: the old reading held
  a long the broker never held (or missed the one it did). If you file a T1135, check it.
- **`tjs sum`'s FX on foreign cash** can gain or lose an in-year overdraft: the cash now goes
  out and comes in in the true order (a write's premium before its buy-back is paid; a long's
  cost before its sale comes in).

Where the account's exports end before a week past the series' expiry, or leave a gap over it,
the day is put in the same order and the run says a Warning that names the export to add
("The order rests on that day's own rows": the entry above). Where they hold the day's rows in
two downloads (overlapping ones with no Account column, or a day split between two), nothing
moves: docs/troubleshooting.md says what to add.

### v2.2.0

#### Carry-back splits that rest on sales with an unknown cost (Canada)

No figure moves on a re-run. What changes:

- **`tjs close-year` stops in more cases** (exit 1, nothing written), naming the sales, as it
  already did for one after the last lock, but only where such a sale's result can change what
  the year carries back: a sale at or before an earlier lock, through a `[carryover] claimed`
  amount that lock left pending or through a lock forced past it; and a year with no loss on
  the books, a claim still pending under one of the 3 years before, and a sale of the year with
  an unknown cost (or one with no year). Give the sale a cost (`tjs find-missing-history`, then
  `tjs run`), or pass `--force` (or answer yes on a terminal) to lock the year as computed. In
  a year with no loss, close-year now runs the carryover ledger when such a claim is in reach;
  if it can't be used, it warns and goes on.
- **The stop's words** say what the sale can change: this year's loss, a loss of this year, or
  how much of an earlier claim is still unmet (naming it); a year with no loss and only earlier
  sales opens "this year's carry-back rests on sales with an unknown cost". The remedy says
  "lock the split" with a loss, "lock the year" without.
- **`tjs checklist`**'s carryover step asks for attention in those cases (a plain `close-year`
  lists it).
- **`tjs estimate`** marks its figures and warns: "carry-back of this year's loss may change",
  or "this year's carry-back may change" in a year with no loss of its own (a balance carried
  in); `--json` adds `carry_back_incomplete`, now with `claims`
  (`{ CLAIM YEAR: [SALE YEARS] }`) where the ledger names them. A year with nothing unused:
  unchanged.
- **New keys:** `tjs carryover --json` adds `carry_back_left_out`
  (`{ YEAR: { CLAIM YEAR: [SALE YEARS] } }`, the project year's only, when there is one). The
  lock's `carry_back_incomplete` (in `carryforwards.net_capital_loss`) is written in those
  cases too, with closing 0 in a gain year, and now also holds `sales` (each sale's `date`,
  `symbol`, `account`) and `claims` beside `years` (and `undated`); a lock written before this
  has `years` only and is read as before. No `schema_version` change.
- **A lock forced past such a sale** is folded, for these marks only, as its re-close would be
  while the sale stays unknown (its balance kept, a typed one too): the next year's close can
  stop on it. That includes a lock forced with an earlier release (one whose
  `carry_back_incomplete` names the years): a year after one that closed with no word before
  can now stop. Its figures stand.
- **Past 8 years of such sales** the ledger does not fold every result: it names every claim
  the year can carry back to, `tjs carryover --json` adds `carry_back_left_out_unchecked`
  (`{ YEAR: COUNT }`), the estimate's and the lock's `carry_back_incomplete` add `unchecked`,
  and the messages say "N years in all, not checked in full": such a stop may be one no result
  can move.
- **`tjs handoff`**'s note on such a record is reworded ("The 2024 record's T1A carry-back
  split can still move ...") and names the sales and the claimed years the lock records.
- **A year closed before this** in one of those cases has no marker: once the sale's result is
  known, compare `carryforwards` in `filed/YYYY.json` with `tjs carryover`, and re-close with
  `--force` if they differ.
- No id changes.

#### The history check, stock dividends while short and the missing-history writer

- **The history check reads a day's rows as the country's engine books them** (TJ-5264). A
  trade settling after its day (a T+1 or T+2 sale) is placed after the day's other rows in
  Canada (by settlement) and by its clock in the US; a split's day keeps its order. **What
  moves on a re-run:** a short that `tjs find-missing-history`, the run's short note and its
  closing line named only because a same-day reinvestment (or another row settled that day) was
  read after the sale is gone; a short that stays has the engine's depth (PeakShort -5 where it
  read -10), and so has the line `--write-missing-history` writes for it. A line it wrote
  before from the deeper reading keeps its quantity: compare it with the new PeakShort. In
  Canada a short can also newly appear: a `.tt` sale with no settlement date settles on its own
  date, so the engine books it ahead of a broker's purchase of that day that settles later, as
  a short sale closed by that purchase. The engine already booked it so; the check now says so
  too (`Warning: 1 position sold in 2025 with no purchase in your files ...`; backlog TJ-5322).
  No gain moves.
- **A stock dividend received while short** (TJ-5281). **Files:** a gains file
  (`work/<account>_gains.json`, `_gains_wash.json`) has a new top-level `stock_dividends_owed`
  (the ids of the rows the engine booked on a short), only when there is one. **What moves:**
  for such a row, where the account's books agree with that reading (its gains files hold, of
  the security, the units its rows give with the row counted as the short's: nothing after the
  cover, or what it bought since), the run's closing `$0 cost` line, its entry in
  `reports/run_summary.json`'s `zero_cost_held` and `tjs find-missing-history`'s $0-cost rows
  are gone, its PeakShort is the short with the new shares (-110 where it read -100), and the
  wash radar holds no units for it (it held the shares: 75 where the books hold 55). Where a
  gains file holds other units, every line stays as it was. No gain moves.
- **Canada: the split of the pooled books per account after such a row** (TJ-5321, its part in
  one account). It counted the row as shares received; it counts it as the engine books it.
  **What moves:** an account's units, cost and SINCE date in `tjs list`, the holdings of
  `reports/<account>_wash.sum`, the `inventory` of `work/<account>_gains_wash.json` and
  `reports/run_summary.json`. Short 100, a dividend of 10, 110 bought back and 50 bought: the
  account held 70 at 280.00 since the cover where the pool holds 50 at 200.00 (`tjs: warning:
  blended SYQ.TO holds 50 but the per-account split accounts for 70 — 20 MORE than the pool`);
  it holds 50 at 200.00 since the day they were bought, and the warning is gone. A short still
  open holds -110 at -500.00 (it read -90 at -409.09). With another account holding the
  security, the short's account no longer holds 20 at 74.00 after the cover. No gain moves, and
  a year closed with `tjs close-year` stays filed: `work/<account>_gains_wash.json` changes
  bytes, and `tjs check-filed` still says `filed 2025: OK`.
- **`--write-missing-history` beside an opening snapshot** (TJ-5243). A line it writes is dated
  the day after an opening snapshot of the symbol that would replace a line dated before it
  (the day before the account's first row otherwise); a line there that the run says a snapshot
  replaced is written over in its place (its indentation, comment and line end kept), the file
  kept as `.bak`, in one line: `margin SYQ.TO: inputs/margin/trades.tt:1 rewritten as ...`.
  **Files:** the writer now changes one line of a `.tt` file it did not write. A guard, not a
  refusal you will meet: every line to write over, in every file, is checked before any file is
  written, and one that changed since the run read it writes nothing (exit 1, naming the line:
  run `tjs run`); an edit of a `.tt` makes the books stale, which the command refuses first.

#### Renames to two symbols

- **A refusal widened** (TJ-5283): two SPLIT rows of one account that rename one symbol to
  different symbols on dates within a week of each other now stop `tjs run` at the merge, as
  two of one day did (`taxjson-merge2: error: dedup: QZO.TO is renamed on 2026-03-02 and
  2026-03-04 in account m to 2 different symbols (rows within 7 days of each other are one
  event): ...`; the tool exits 2, the run 1). Before, both were booked and the first applied.
  The rows are now judged as ticker.map maps them: two holdings the map makes one, each renamed
  to another symbol, are refused too, and two new symbols the map makes one are no longer
  refused (booked once, with the `duplicate split` line). Each row is named by its file as the
  project holds it, a `.tt` row with its line (`inputs/m/a.tt:2`; `a.tt` alone before). **What
  moves:** a project with such rows stops until one row is fixed; one refused before for two
  new symbols its ticker.map makes one now runs (its figures are those of the one rename).
  **What to do:** where the message says the rows were written under symbols ticker.map makes
  one holding (two listings, each renamed by its issuer), both can be right: add the ticker.map
  line it names (`GLOBAL QZAX.TO QZA.TO`), then `tjs run`. Otherwise keep the right row (delete
  the `.tt` line named, correct the file named, or
  `tjs elect <account> --set <event id>=ignore`). No id, file or `--json` shape changes.

#### The run's sweeps of work/

- **A run notes each file it builds in work/.deps as it writes it** (TJ-5273). The record of
  every output a stage builds holds a `pending` hash until the run completes (the commit drops
  it); a stopped run leaves it, and the next run's cleanup reads it as taxjson's: the parse of
  an export taken out after a stopped run is removed (with its `.diag`, `_corp.json` and
  `_transfers.json`), no longer moved to `work/kept/`. No figure moves; no file changes name.
  **What to do:** nothing; delete what an earlier run moved to `work/kept/` that way.
- **A full run moves an output it cannot vouch for to `work/kept/`** (TJ-5274). What the last
  run built and this one does not (an account taken out of taxjson.toml, an export or a kind
  gone), edited since taxjson wrote it or with no record of taxjson's, was kept in place and
  said ("kept N files ..."); it is moved to `work/kept/` with its `.diag` and the files beside
  it, its record in work/.deps removed, and named once with where it went. A report of the kind
  (reports/<account>.sum edited) goes there too. **Files:** such a book is no longer in work/:
  no view, planning tool or history check counts its trades, and the run no longer warns that
  work/ carries the account's artifacts. **New refusal:** when work/kept is not a folder (a
  file or a link), the run stops, exit 1, naming the file. The `--json`, the books' figures and
  the exit codes of a run that moves nothing are unchanged. **What to do:** look at
  `work/kept/` and delete what you do not need.

#### `tjs audit` and broker cancellations

- **`tjs audit` after a broker cancellation of part of a fill (`type=trade_cancel`):** the
  reduced fill is checked against the parsed fill and the cancellation (`pool trades`: counted
  tied or mismatched, no longer "with no parsed row"), and so is the FEE row of a commission
  kept on a trade cancelled in full (`other pool rows`). `--json`, where a book has such a row:
  a new `pool_trades.reduced_rows` list (`id`, `action`, `type`, `symbol`, `date`, `quantity`,
  `origin`, `parts`: [{`source`, `line`, `role`: `fill` | `cancellation`}], `ties`, `failure`),
  the row gone from `pool_trades.untraced_rows`; a `pool_other_rows.rows` entry with `origin`
  and `parts` and `ties` true / false (an entry with `origin` and `ties` null is still one with
  no parsed row); an event the run reduced has an `origin` and its `sources` are the fill and
  the cancellation, each with a `role` (it had none and a warning). `pool_trades.untraced` and
  `pool_other_rows.untraced` fall by those rows. **Exit code:** a book whose reduced fill (or a
  futures close's settled P/L so reduced) differs from the two netted now fails the audit
  (exit 1, `--json` `failed`); it passed at exit 0. Nothing in the books moves (TJ-5270).

#### `tjs sum` and `tjs estimate`: the TOTAL COST column (Canada)

No figure moves.

- **Text:** the FOR THE RETURN block of `tjs sum` and `tjs estimate` has one more column, TOTAL
  COST (COST(ACB) + OUTLAYS), between OUTLAYS and GAIN, and its legend line is longer ("GAIN =
  PROCEEDS − COST(ACB) − OUTLAYS = PROCEEDS − TOTAL COST, the allowed gain; …"). A script that
  reads that table's text by column position needs the new column. Every figure is as before.
  The column is never dropped for width. At a terminal narrower than the table (about 117
  columns for the demo's line names) the SCHEDULE 3 LINE label shortens first (`shares &
  units (P1) (10689/10690)`, down to `(P1) 10689/10690`: the line codes stay whole); only then
  DENIED drops, with a `! ` line giving its total; narrower still, one record per line, TOTAL
  COST in each. Under 116 columns the legend ends "…, after DENIED (superficial losses)."
  (backlog TJ-5333).
- **`--json`:** `tjs sum --json` and `tjs estimate --json` add `total_cost` beside `proceeds`,
  `acb` and `outlays` (on `filing.lines`, `filing.accounts` and `filing.totals`), equal to
  `acb` + `outlays`. No key moved and the `schema_version` is unchanged.
  `tjs form-export --json` is unchanged, and so is a US project's Form 8949 block.
- The two new commands, `tjs gains-base` and `tjs gains-cra`, ask nothing of you.

#### IB income with no ISIN, negative prices, `.tt` round trips, a stock dividend after its short was covered

Figures a re-run moves (run `tjs run`; a closed year's lock is compared by `tjs check-filed`):

- **Interactive Brokers income rows with no ISIN** (an older statement's "ZZQ Cash Dividend …",
  no `(ISIN)` after the ticker; TJ-5250). Where the account holds the ticker only under a
  currency's code (`ZZQ.EUR`), its dividends, payments in lieu and withholding move from
  `ZZQ.US` to that listing (a Warning names the line that confirms it,
  `GLOBAL ZZQ.US ZZQ.EUR`); where the statement's Financial Instrument Information gives the
  ticker one venue, to that venue's listing. The rows' ids change with the symbol. The amounts
  and their year do not move; `tjs divs`, the dividend estimate and a T1135 row list them under
  the new symbol.
- **A stock dividend posted after its short was covered** (both countries; TJ-5282), where the
  row carries an ex-dividend or record date on or before the cover: the new shares are no
  longer held at $0. `tjs list`, the holdings report, the US lots and a Canadian account's
  share of its pool lose them (an account that covered with one purchase and stayed long showed
  the row's shares on top of its own); a later sale of that many shares opens a short instead
  of a gain of its whole proceeds; Canada: the "entered at $0 cost" line is gone for the row,
  and a loss in the 30 days before it is no longer denied against it. The run's closing "$0
  cost" line and `tjs find-missing-history` stop listing the row; a `[[distributions]]` entry
  dated after it is sized on the shares held (it counted the row's shares, in the cost
  `tjs list` and `tjs t1135` show); `tjs wash-radar` and the holdings report's `trades` leave
  the row out. The cover's own gain does not move, until you give the row what delivering the
  shares cost: a Warning names the line (`… type=stock_dividend ex=DATE delivered_cost=AMOUNT`,
  in a `.tt` file in place of the broker's row), and the cover's gain then falls by that
  amount. Where the cover is in an earlier tax year, that year's gain falls: the Warning names
  both years, and `tjs check-filed` shows the difference against a filed year. Where another of
  your accounts holds the security, the books pooled across accounts do not book the amount: a
  `Warning: pooled short:` line on the run's console says so. Where the `[[distributions]]`
  sizing, made before the gains run, and the gains run read such a row differently, the run
  says so for the row (`Warning: stock dividend: ZZQ.TO (margin): the row of 10 share(s) on
  2025-04-01 was read as …`): check the ADJUST row it names. A row with no date does not move;
  a Warning says it may be the short's. A registered account's row does not move either: it
  cannot be short. A row received while the short was still open is not this change: it is
  booked on the short, as v2.1.0 booked it, and the gains files name it in
  `stock_dividends_owed` ("The history check, stock dividends while short and the
  missing-history writer", above; TJ-5281); a row booked as no shares is named in
  `stock_dividends_after_cover` (below).
- **What does not move** (TJ-5282). US, a stock dividend beside a lot with an earlier date (an
  opening snapshot or a lot moved in after a short was covered): the row is booked on that lot
  as before, and the wash-sale figures are the ones v2.1.0 gave. A `[[distributions]]` amount
  of a security an account held on the ex-dividend date by an `OPENING ... cost=unknown` line
  counts the dividend's shares, as v2.1.0 did.

New refusals:

- **`tjs run`, an IB statement**: an income row with no ISIN that nothing places stops the
  parse (exit 1), naming the lines and the ticker.map line to add (`QUOTE ZZQ.US ZZQ`, or
  `GLOBAL ZZQ.US ZZQ.SUFFIX`).
- **`tjs run`, any export**: a trade row of an option on a future at a price below 0 stops the
  account's files (exit 1), naming the file and line. It was booked as written (TJ-5261).
- **A `.tt` TRANSFER line with a negative price** is refused, naming the line (`tjs run`,
  `tjs check-tt`; TJ-5262).
- **`taxjson-convert-tt`** refuses a row whose kind no `.tt` line carries (exit 1, nothing
  written): a `lot_move` leg, and any row whose `type` its line would not read back with
  (TJ-5210).

Files and ids:

- **`.tt` files written by `taxjson-convert-tt`** (TJ-5210): the lines of a section 355
  spin-off, a section 356 exchange, a sheltered account's transfer in the loss-rule context, a
  listing journal and a netted own-account move end with their kind (`type=spinoff_355`,
  `type=reorg_356 boot=…`, `type=transfer_custody`, `type=transfer_rewrite`,
  `type=listing_journal pair=…`, `type=own_account_move`) and read back as the same rows, with
  the ids those rows have. A file an older release wrote from such rows reads them as ordinary
  rows under other ids: convert the book again and replace the file.
- **`tjs events`**: the same tokens on those rows' lines; a row no line carries ends with
  `not_tt=row_type` (a fourth value beside `in_kind`, `cash_leg`, `dates`).
- **A new `.tt` token**, `delivered_cost=AMOUNT`, on a `type=stock_dividend` line only (above
  0; refused elsewhere). `taxjson-convert-tt` and `tjs events` write it from the row's
  `delivered_cost`.
- **The gains files** (`work/<account>_gains.json`, `_gains_wash.json`, `_raw_gains.json`,
  `_raw_base_gains.json`) gain a top-level key, `stock_dividends_after_cover`: the ids of the
  stock dividend rows booked as no shares, written only where there is one, beside
  `stock_dividends_owed` (the rows booked on a short still open, TJ-5281). A US cover's gain
  row gains `stock_dividend_delivery` where a delivered cost joined it. Nothing else in them
  changes.
- **`taxjson-gains`**, the stand-alone tool, takes `--registered-book` for the book of an
  account that is not taxable; `tjs run` passes it from the account's type in taxjson.toml. A
  script that runs the tool on a registered account's book without it applies the covered-short
  rule to that book.
- No other `--json` output changes, and no other exit code.

### v2.1.0

#### Unknown-cost openings: opening snapshots and dated renames

Figures a re-run moves (run `tjs run`; a closed year's lock is compared by `tjs check-filed`):

- **An `OPENING ... cost=unknown` line dated on or before an opening snapshot of the same
  symbol** (or of the symbol a rename made it) no longer opens its units. Canada: the sales
  that drew on them move from the manual-reporting list into `tjs sum`, Schedule 3 and the
  estimate, at the snapshot's cost; the position, the holdings handoff, T1135's units and the
  superficial-loss windows lose the phantom units. US: the gain does not move; the phantom lot
  of unknown basis is gone from the holdings. The run names each such line
  (`ATTENTION: opening:`): delete it. `tjs find-missing-history` lists the line under REPLACED
  (it was STALE), and the checklist's missing-history step says it is replaced and asks for the
  deletion (`tjs close-year` stops on that step until then, or takes `--yes`).
- **A replaced line answers for nothing.** A transfer-in of its symbol (Questrade, RBC) that
  the line used to answer for is booked at the broker's stated book value again (an
  `ATTENTION: transfer-in:` line; its sale gets that cost), and a later sale with no purchase
  is listed as one (the run's "go short" note, the closing Warning, AFFECTS in
  `tjs find-missing-history`), no longer as covered.
- **A dated `RENAME` whose old symbol is held only through an `OPENING ... cost=unknown` line**
  now books: the units move to the new symbol. The sale of the new symbol moves from "sold with
  no purchase in your files" (an open short, in no list) to `manual_reporting_required` (a sale
  at an unknown cost, listed by the run, the checklist and `tjs form-export`); the old symbol's
  units at an unknown cost and the new symbol's short position are gone from the holdings.
  `tjs renames --pending` no longer counts that line as one that books nothing (its exit code
  moves from 1 to 0 when nothing else is pending).

Files and `--json`:

- `tjs renames --json`: a `carried` entry gains `cost_unknown: true` when its position holds
  units opened at an unknown cost (absent otherwise), and its `qty` / `qty_after` now count
  those units for every rename (a broker's row and a `.tt` SPLIT line too: the view walked the
  books on disk, which never hold the openings); `book_cost` is unchanged. A rename that now
  books is under `renames`, not `unused`, and `pending` no longer counts it.
- The books (`work/<account>_base.json`, `_raw.json`, a crypto account's `_mapped.json`): a
  rename `SPLIT` row where a dated RENAME meets an unknown-cost opening; an opening row's
  `opening_cut_legs` may hold a leg of action `OPENING_BALANCE`
  (`<date> <qty> 0.0 OPENING_BALANCE [<symbol>]`: the `cost=unknown` line the snapshot
  replaced); the merge's `metadata.opening_cut` lists that line's row. A gains document's
  missing-history log entry of a replaced line has `inserted: false` and
  `replaced_by_snapshot: {symbol, date}`.
- No row id changes here; besides the refusals below, the one exit code that moves is
  `tjs renames --pending`'s (above: 1 -> 0 for a rename that now books). `taxjson-merge2` and
  `taxjson-ticker-map` take `--incomplete-history DIR` (the run passes the project folder).

New refusals (`tjs run` stops, exit 1, where it ran before; each names the file, the line and
the remedy):

- **`... (OPENING <date> <SYMBOL> <qty> cost=unknown) is read two ways`**: a `cost=unknown`
  line whose symbol became an opening snapshot's symbol only through a rename in ANOTHER
  taxable account's rows. Add the `RENAME <date> OLD NEW` line the error prints to a .tt file
  of the line's account, or delete the line. (Every command that pools those books refuses
  alike: the blended gains, the radar, T1135.)
- **`the opening balance of <SYMBOL> dated <date> (<n> units) does not fit the rows it replaces`**:
  a `cost=unknown` line dated on or before a snapshot, with a buy of the tax year before it,
  whose units together exceed the snapshot's. Delete or correct the line, or correct the
  snapshot.
- **`would leave out N return(s) of capital of the <year> tax year ... The walk back from the
  snapshot passes <file:line> (OPENING ... cost=unknown), whose cost is unknown`**: a return of
  capital of the tax year dated before a `cost=unknown` line that a snapshot replaces: the cost
  left after it cannot be read through the line. Delete the line, or replace it with the
  purchase and its cost (a `.tt` BUYSELL line), or take the snapshot before the return of
  capital.

#### Interactive Brokers: income rows

- **An income row whose ISIN names no market is booked only on evidence of its listing**
  (TJ-5016). An ISIN country with a home market in taxjson's table (`CA`, `US`, `GB`, `AU`) is
  read as before. For any other country (`IE`, `LU`, `DE` ...):
  - **A new refusal.** A dividend, payment in lieu, return of capital or withholding row that
    the account's holdings do not place stops `tjs run`: "… the ISIN's country (IE) is where
    the issuer is domiciled, not a market, and nothing says where ZZQ is listed … refusing to
    book 2 rows (1 dividend, 1 withholding tax) on ZZQ.L, a guess"; or, where the account holds
    two listings of the ticker, "… the account holds ZZQ as ZZQ.TO (first row …) and ZZQ.US
    (first row …), and the statement does not show which holding the rows belong to"; or where
    the statement's instrument list gives the ISIN two listing exchanges. Before, an Irish ISIN
    was booked on `ZZQ.L` and any other country on `ZZQ.US` (with a warning, now gone). **What
    to do:** add the ticker.map line the message names: `QUOTE ZZQ.L ZZQ.L` (any line naming
    that symbol) when that is its listing, `GLOBAL ZZQ.L ZZQ.US` to the listing held; or add
    the statement that holds its trades or its Open Positions row. A ticker.map line that names
    another listing of the ticker, or a `.tt` line, is not read as its listing. The run's exit
    code is the one every parse refusal has (1).
  - **A v2.0.0 behaviour that changes.** A return of capital of such a security whose only
    listing in the statement was first bought after the payment was kept by v2.0.0 on the
    ISIN's listing (`ZZQ.L`) and listed as an `ATTENTION` (`Undated listing`). The ISIN's
    listing is a guess for these countries, so the run now stops there: "… the account holds
    ZZQ as ZZQ.US (first row 2026-09-01), which no dated row shows held on the payment's date:
    a return of capital is not moved onto such a listing". **What to do:** as the
    `Undated listing` text said (a statement with the Open Positions section, or every trade
    from before the purchase), or the `GLOBAL ZZQ.L ZZQ.US` line the message names. A Canadian,
    US, British or Australian ISIN keeps the v2.0.0 behaviour.
  - **Rows that move to another symbol.** The dividends and withholding of a ticker whose one
    listing in the account is under a currency's code (a line IB trades in euros, `ZZQ.EUR`)
    move from `ZZQ.L` (or `ZZQ.US`) to that listing; the run's console says so once a security
    ("ZZQ income booked on ZZQ.EUR ... by its name alone") until ticker.map has the line it
    names (`GLOBAL ZZQ.L ZZQ.EUR`); with no holding, a row whose ISIN the statement's Financial
    Instrument Information lists with one Listing Exch taxjson knows moves to that venue's
    listing (an Irish company on the NYSE: `ZZQ.US`, not `ZZQ.L`). The rows' ids change with
    the symbol; `tjs divs`, `tjs div-estimate` and the T1135's rows show the income under the
    listing held. Amounts, currencies and the country a report gives the income (the ISIN's) do
    not change. A return of capital is not moved to a holding under a currency's code by
    itself: the run stops and names the `GLOBAL` line that moves it; with that line it is
    booked on the holding's listing (before, it sat on `ZZQ.L`, a symbol with no holding).
  - `src/taxjson/data/markets.toml`: `IE` left `[isin_country_suffix]` for the new
    `[isin_domicile_suffix]` (the suffix a listing is looked for under first).
- **Two distributions of one security on one pay date** (TJ-5013, TJ-4902, TJ-4903). No booked
  amount moves. On a re-run, where a security has two Change in Dividend Accruals rows of one
  pay date (or of pay dates as near a row's date):
  - each Dividends row of the day carries its own accrual's share count, rate and ex date (the
    second of two dividends: 100 shares at 0.50, not 125 at 0.40 with the first one's ex date);
    the rows' ids change with them, and `tjs divs` and `tjs div-estimate` move to the right
    figures. In a US project a rule keyed to the ex date (a payment in lieu charged on a short
    sale) reads the row's own;
  - a statement that stopped ("IB paid the distribution … as 4 rows of different character …
    does not account for their 70.00 USD") because a special dividend stating its rate shared
    the pay date now parses;
  - **a new refusal:** "… 2 distributions share the pay date … refusing to guess the
    distribution each row pays" where the rows' rates, amounts and shares do not match the
    accruals one way: the cash is neither accrual's (v2.0.0 took the first accrual's rate), or
    a reversal and its re-post sit beside a second dividend with no rates stated. **What to
    do:** write each row's per-share rate into its Description as IB prints it
    (`USD 0.50 per Share`, in the row's currency);
  - **two new Warnings on the run's console**, each once a security: "no ex date recorded for 2
    dividend rows", where the two accruals state the same shares and rate (or the row is paid
    in another currency than both) and the rows do not say which each pays: the rows are booked
    as before, without an ex date (before, the first accrual's); and "the shares and rates
    booked are one of 2 readings the dividend rows' amounts fit", where the rows' cash fits the
    accruals two ways in whole shares that give a row different shares or rates: the detail
    (`tjs run --details`) gives both, and a rate stated on each row settles it.

#### Row ids, corporate actions and stock dividends

- **The ids of corporate-action rows and of rename rows change** (TJ-4985). A row's id now
  holds the corporate event that made it (every row `tjs elect`'s elections emit, a sheltered
  account's defaulted event, a `.tt` trade, income, ADJUST or SPLIT line with `corp=`) and a
  rename's destination (a SPLIT row whose new symbol is not its own: a broker's ticker change,
  a `.tt` SPLIT or RENAME line, a ticker.map dated RENAME, an IB contract-id rename). Every
  other row keeps its id, a plain split included. The new ids show wherever a row id does:
  `work/*.json` (`id`, a gain row's `id`, `replacement_lot_ids`), `tjs events --json`,
  `tjs trades --json`, `tjs divs --json` and `tjs audit` (`--json` `events[].id`, and the `#…`
  in its text). Nothing you keep by hand refers to a row id (elections are keyed by the event
  id, which does not change). A `.tt` SPLIT line now takes `corp=EVENT election=NAME` at its
  end, and `taxjson-convert-tt` and `tjs events` write them for a rename a corporate action
  made, so the line reads back as the same row; any other `key=value` on a SPLIT line is
  refused, naming the line. **What to do:** `tjs run`; a script that stored such an id reads
  the new one.
- **Figures that move on a re-run:**
  - Two corporate events of one parent on one day with the same allocated amount (both
    countries): the parent's cost falls by both amounts; before, by one, so the two holdings
    cost more than was paid. A later sale of the parent has a larger gain by the lost amount.
  - US, a §355 spin-off that moved the whole basis of a lot that had replaced a loss, the lot
    then sold and another account's loss within 30 days of its purchase: that loss is allowed
    and the first sale keeps its own figure. The year's total is unchanged; the Form 8949 rows
    and each account's figures change.
  - US, a stock dividend whose ex-dividend date falls before a §356 exchange of part of the
    holding: the holding's basis rises and the basis of the shares received falls by the same
    amount (1 - 1/ratio of what the exchange carried), or the new shares paid on the exchanged
    ones are a $0 lot with an ATTENTION line. Later sales of either security move with it.
  - A stock dividend received while short (both countries): no gain on the dividend's date, the
    whole gain at the cover, and no shares left held (140 and 20 shares at 80 became 60 and
    none in the example). A year filed with such a row overstated its gain. The loss rules read
    the row the same way: a loss that was denied against the shares the row seemed to add
    (Canada: held 30 days later; US: bought past the short at the cover) is now allowed.

  **What to do:** `tjs run` each year that holds such rows; `tjs compare filed` shows what
  moved against a closed year.
- **A new refusal:** two SPLIT rows of one account that rename one symbol on one day to
  different symbols stop `tjs run` at the merge
  (`taxjson-merge2: error: dedup: … is renamed on … to 2 different symbols`; the tool exits 2,
  the run 1), naming each destination with its file. Before, one was dropped or the first was
  applied. **What to do:** keep the right row (delete the `.tt` line, correct the file named,
  or `tjs elect <account> --set <event id>=ignore`).
- **New ATTENTION lines** (on the run's console and in the `.sum`; they count wherever
  ATTENTION lines do): `SYMBOL: stock dividend of N share(s) on DATE while short M: booked as
  the short's to make good …` (US-STKDIV-06; Canada:
  `… while ACCOUNT is short the security: booked as the short's to make good …`, CA-STKDIV-02),
  and the US lines for a stock dividend's shares that a §356 exchange took, for a short open
  beside shares held, and for a short not open at the entitlement date. A Canadian run no
  longer prints "entered at $0 cost … add that cost" for a stock dividend booked on a short.
  Two rules are new in `tjs tax-logic`: `US-STKDIV-06`, `CA-STKDIV-02`. In Canada the account
  that received the row decides (its own position), so the books pooled across your accounts
  read each row as the account's own books do.

#### Broker files and `.tt` lines

- **Questrade: stock-dividend, cash-in-lieu, reinvestment and interest rows carry the clock of
  their Transaction Date** (TJ-2381, TJ-5017), not 09:30:00 (a cash in lieu's sale: not
  09:30:01): 00:00:00 in the web export. Their row ids change with the time: re-enter anything
  saved against the old id of such a row. What moves, and for whom: the order of such a row
  among the rows of its day. In Canada, where a trade stands at its settlement date, that is a
  row that settles the same day: a sale settled on its trade date, a BRW journal, a TF6
  transfer, a `.tt` line or another account's row of that day. Example: 100 shares held at
  10.00, a 10-share stock dividend and, listed after it, a same-day-settled sale of 110 at
  10.00: it was a sale of 100 and a short sale of 10 covered by the dividend, and is one sale
  of 110 with a gain of 100.00. In a US project (trade date and clock) it is any trade of the
  security that day. A return of capital stays at 09:30:00. The cash ledgers (`tjs fx-cash`, v1
  and v2) walk the same rows by their clocks. What cannot move there: a reinvestment and the
  cash that pays it at the same clock (a dividend of the same security, an interest credit),
  whichever the export lists first: the credit is ordered before the purchase. A reinvestment
  at the export's midnight paid by a return of capital is placed at that row's 09:30:00, after
  it: the time and the id it had before (TJ-5265), so a same-day-settled sale at midnight is
  still replayed before it, as on v2.0.0, and the run's "go short" line says so (TJ-5267). What
  can, each time one overdraft (or one BORROWED line) fewer than before: an interest row that
  stood at 09:30:00, after a midnight purchase listed below it, now precedes it as the file
  lists them; a return of capital listed after the reinvestment it pays is now ordered before
  it. A reinvestment with a real clock keeps it, whatever clocks its credits have. **What to
  do:** `tjs run`, then compare `tjs sum` and `tjs fx-cash` with the ones before.
- **RBC Direct: five new refusals, one row now booked** (TJ-2383, TJ-5021). Booked: a row under
  an Activity taxjson does not know whose Description says Sell (`NAME - Sell`), a sale whether
  its Quantity is signed or not (it stopped the account: "Value … does not fit |Quantity| …").
  Refused, naming the line: a Buy or Sell row whose Description ends with the other verb
  ("Activity 'Sell' but the Description ends "- Buy""; it was booked by the Activity); under an
  unknown Activity, a Description with both words, and a `- Buy` row with a negative Quantity
  (it was booked as a sale); a Sell row whose Value, the cash before commission, is negative
  ("Activity 'Sell': a sale, but the Value -90.00 is cash paid out, a purchase"; it was booked
  as a sale with negative proceeds, on every release); and under an unknown Activity a row
  whose Description gives one direction and whose Value the other (a sale's Value is cash in, a
  purchase's cash out). Unchanged: a sale whose commission is larger than its proceeds (a
  positive Value, a negative Amount) books; a Buy row whose cash is written positive books as
  the purchase, by its magnitude; an export with one money column: its Buy and Sell rows are
  read as before (one column cannot tell a purchase's cash from a commission larger than the
  proceeds, and a penny option close pays more than its Quantity x Price); under an unknown
  Activity, a row read as a sale from its Description that pays Quantity x Price or more, and
  one read as a purchase with positive cash, are refused. **What to do:** correct the cell that
  is wrong from the statement, or delete the row and enter the trade as a `.tt` BUYSELL line.
- **Webull: a trade row's Type Code must be one taxjson knows** (TJ-2388, TJ-5022): `OPC`,
  `OPP` (options), `SHS`, `STK`, `EQ` (shares); a blank cell is read as before. Refused, naming
  the line: any other code ("has Type Code 'XYZ', not one this parser knows"); an `OPP` row
  whose description is not a readable contract (it was booked as shares of the underlying); an
  `STK` or `EQ` row whose description reads as a contract (it was booked as that option).
  **What to do:** correct the row from the statement or enter the trade as a `.tt` line; a book
  that held such a row loses the wrong position once the row is corrected.
- **`.tt` files: a negative price is read only on a futures contract's line** (TJ-5031).
  Refused, naming the line: a BUYSELL or ASSIGN line of a share, an option or an option on a
  future at a price below 0 ("BUYSELL price -10 is negative: only a futures contract … trades
  below 0"; a share's stopped the run later, at its row check, and an option on a future's was
  booked as written); a `type=trade_cancel` line selling a future at a negative price whose
  negative total does not fit, or that has no size. An ASSIGN line of a futures contract is
  refused where it is written, at any price ("ASSIGN line of the futures contract …: only
  BUYSELL fills of a futures contract can be booked"): no new stop, since `tjs run` already
  stopped on such a line at the futures settlement, naming the row by its id; the message now
  names the file and line, and `tjs check-tt` lists it. **What to do:** write the price above
  0; write a future's ASSIGN line as BUYSELL; for a cancellation, the total the message gives
  and the size (`x1000`). `tjs check-tt` lists the lines.

#### Figures that move: the engines and the brokers' rows

- **Canada: a sale a hair past the holding** (TJ-4990, TJ-1347). A trade larger than the
  position it closes by a millionth of a share or less (a coin: by float noise) kept only the
  closing part's share of its amount. A re-run moves two things: where the dropped part was
  under half a cent, the disposition's proceeds (or a cover's cost) rise by that fraction of a
  cent; where it was more, the books gain a position the other way (a short of the excess at
  its proceeds, in `tjs list` and the inventory), and the money that was in no total is in it.
  The disposition's own row is unchanged in that case. The run itself names no such position:
  look in `tjs list`, which prints its units as `-0` (TJ-5233). **What to do:** nothing, unless
  `tjs list` now shows a tiny short you did not expect: correct the export's quantity or add
  the purchase.
- **Canada, RBC: only a purchase marked "COVER SHORT." closes a short** (TJ-4993, TJ-1357). A
  purchase with no marker, made while the account was short and held no shares, was booked as
  the cover. In RBC's exports it is now a long purchase, in whichever file it is, and the
  marked row closes the short (docs/brokers.md). Figures that move on a re-run: the cover's
  gain or loss (now on the marked row's date and cost), the cost and gain of later sales of the
  shares the unmarked purchase bought, the purchase named by
  `NOT in the totals: … buy closing a short sold before your files`, and, where no marked
  purchase follows in the files, a short that now stays open beside the shares bought: the run
  says `Warning: Long and short: SYMBOL (ACCOUNT): the account's rows end with N held and N
  short of the same shares`. **What to do:** add the export that holds the marked cover; if the
  broker's row truly has no marker, record the cover in a `.tt` file in place of that row (a
  `.tt` purchase covers, as before). Interactive Brokers and Questrade rows, `.tt` lines and
  the generic importer's rows: no figure moves. New on a re-run for them, with no figure moved:
  where such a purchase covered a short and a marked cover of the same position follows, the
  run says `Warning: Marked cover: SYMBOL (ACCOUNT): the purchase of N on DATE (FILE) carries
  no cover mark …`, naming both rows. Neither Warning changes an exit code.
  `tjs find-missing-history` and the run's "cover of a short opened before your files" line now
  read the covers as the books do: a marked cover after a plain purchase is no longer listed,
  and `--write-missing-history` drafts no short line for it. **What to do:** if you added such
  a drafted line (`OPENING … -N cost=unknown`) for a short that is in your files, remove it.
  **`--json`: one more key, on RBC rows only.** RBC trade rows carry a new field,
  `"short_marks": "description"`, in the work files (`tjs run` rebuilds them) and in the views
  that print book rows: `tjs audit --json` (each event's `sources[].row`),
  `tjs events --all --json` and `tjs trades --all --json` (`rows[]`). Nothing is removed or
  renamed.
- **A `.tt` purchase whose shares moved to another of your accounts** (TJ-5003, TJ-1354). It no
  longer covers a transfer-in that arrives more than 45 days after the move out: the arrival is
  booked at the broker's stated book value. On a re-run `tjs transfers` (and its `--json`
  `arrival` field) says `book value` where it said `.tt covers`, the run adds
  `Warning: Transfer-in: ACCOUNT: 1 booked at the broker's stated cost`, the holdings gain the
  arrived shares at that cost, later gains fall by it, and a "position goes short" line can go.
  The same when the shares later moved back to the account. A US project moves the same way
  (the moved lot keeps its cost in the receiving account; the arrival is a lot of its own at
  the book value). **What to do:** check the book value (`tjs transfers`), as for any arrival
  booked at one.
- **Canada: a new Warning, no figure moves** (TJ-4992, TJ-4410). A run now says `Warning: Share
  exchange: SYMBOL: the DATE loss is not tested against the DATE exchange of OLD (ACCOUNT)` for
  a merger elected `rollover_s_85_1_5` (or a registered account's merger) within 30 days of a
  loss on the shares it brought, in any of your accounts, where those shares are still held 30
  days after the loss, mid-run and in the closing list; the captured line
  (`warning: ATTENTION: [end of run] share exchange: …`) is in `work/ACCOUNT_gains.json.diag`
  and the `.sum` DIAGNOSTICS. Nothing is denied and no exit code changes (`tjs run --strict`
  included). **What to do:** review the loss (docs/limits.md "A share exchange is not an
  acquisition for the superficial-loss rule").

None of these four changes an id or adds a refusal. `--json`: one key added to RBC trade rows
(`short_marks`, above); `tjs transfers --json`'s `arrival` value moves for the arrivals above,
with the gains figures.

#### The year end and other commands

No filed figure moves: no book, gains or close-year lock changes. Planning figures, the audit's
exit code and two refusals do:

- **`tjs div-estimate` figures move (planning numbers, never a filed figure)** (TJ-5050,
  TJ-5051). A payer whose schedule the books settle and whose overdue dates fall in a stretch
  the books show no shares held through the half period before them is no longer `stopped` or
  `late` for them, where the books' trades end at the shares held now and show shares held
  before each payment: its row is `ok` and projected again (the 12-month and rest-of-year
  amounts, `--json` `status`, `window_amount`, `rest_of_year_amount`, `projected`), with a new
  flag line ("N quarterly date(s) not counted as missed payments: the books show no shares held
  through the 45 days before each (...)"). In an account that combines several broker accounts,
  one broker account short the symbol, the sale marked a short by the broker, no longer reads
  as the shares not held: a payer with one to three payments that such a date kept assumed
  quarterly is read as before (`frequency_assumed` false, `1 payment` / `irregular`, the pro
  rata amount). A date during a move between accounts (out before it, in within 5 days, after
  it) reads as held: a payer assumed quarterly with no payment on such a date is no longer
  assumed. `tjs div-estimate ACCOUNT` reads each row as the unfiltered command does.
  `schema_version` stays 1. **What to do:** nothing; a script comparing the output finds those
  rows changed.
- **New stop: `tjs div-estimate ACCOUNT` on another account's damaged books** (TJ-5050). It now
  reads every account's books for the check that excuses a date (so a row reads the same
  filtered or not): a damaged `_raw_gains.json` of another account now stops the filtered view
  too, naming the file, where v2.0.0 let it through. **What to do:** re-run `tjs run` to
  rebuild it.
- **`tjs run` moves files it did not write out of work/'s account files** (TJ-5071). A
  `work/<account>_<x>.json` of yours, a link there, or a parse edited since taxjson wrote it,
  under no current export of the account, is no longer deleted ("removed stale ... (its input
  files are gone)") nor read by the reports: it is moved to `work/kept/` with its `.diag`, and
  the run names each file once with where it went. With work/ a link to a folder in the
  project, the run's sweeps go into that folder as into a plain work/: a removed account's
  books there go with its reports. **What to do:** look at `work/kept/` and delete what you do
  not need (taxjson deletes nothing there).
- **New refusal: `tjs unclose-year`** (exit 1, nothing changed) when a folder beside the year
  may be a later year closed and cannot say: it holds a later year's lock and its taxjson.toml
  cannot be read, is not valid TOML, is a link to nothing or sets no `year`, it is named as a
  later year with no taxjson.toml, or its `filed/` cannot be listed (TJ-5088). That includes a
  readable later year whose `filed/` cannot be listed (mode 000, say), which reopened before as
  no lock was seen: "../2025 may hold the lock of a later year than 2024: ../2025/filed cannot
  be listed (Permission denied)", with "Repair ../2025/filed, then reopen the newest year first
  (`tjs -C ../2025 unclose-year`), then 2024". **What to do:** repair what the message names (a
  `filed/` folder's permissions: `chmod u+rwx ../2025/filed`) and reopen the newest year first,
  or move the folder out if it is not a later year of the project.
- **`tjs checklist`:** in a project with `[settings] prior_year_record`, the fingerprint of the
  kept verdicts gains the entry `prior_year_record lock`; the first `tjs checklist` after the
  upgrade names it among the changes (the version change stales them anyway) (TJ-5089).
  **What to do:** `tjs checklist --run`.
- **`tjs audit`'s exit code:** a futures close after a partial broker cancellation ties now
  (exit 0, it was 1); a cancellation the audit cannot place as the books did is a failure
  naming it (exit 1, `--json` `failed`) (TJ-5193). Nothing in the books moves.

### v2.0.0

#### `tjs run` and `tjs sanity`

- **`tjs run` no longer compares positions with the broker's holdings files: `tjs sanity` is a
  step of its own** (TJ-5170). A full run on a project with holdings files (a snapshot in the
  year's `holdings/`, an account's `holdings = [...]`) no longer ends with
  `==> Checking positions against the broker's holdings files` and its messages ("positions
  match …", "positions differ …", "holdings check could not run", "holdings check incomplete",
  the `tjs sanity: note:` lines). Its closing list says
  `Info: positions not yet compared with the broker's holdings files — tjs sanity` instead;
  `reports/run_summary.json` is as before (the line is not in it: a holdings file is a
  check-only input, and `tjs compare filed` on a year closed before the upgrade still finds the
  reports unchanged). **What to do:** run `tjs sanity` after `tjs run`, or
  `tjs checklist --run` (its sanity step runs it, as before); a script that read the run's
  output for those lines reads `tjs sanity`'s (exit 1 on a difference, 2 on an input it cannot
  read). Nothing in the books moves, and a run's exit code never depended on the check. The
  `holdings/README.txt` an earlier `tjs init` wrote still says the end of `tjs run` compares:
  it is a note nothing reads (delete it, or keep it).

#### Carry-backs (Canada)

**A typed balance no longer answers what an earlier year carried back (Canada).** This can
stop a `tjs close-year` that went through on v1.1.0 or earlier. It applies to a project with a
`[carryover] claimed` entry, a year before the project year that has no close-year lock, and
`[estimate] other_losses` typed in (in this project, or as the opening of the first lock after
that year). Up to v1.1.0 the balance was set against the books' nets: 60 carried in after a
loss of 100 said the loss year carried back 40, and where that was all the claim allowed (or a
lock before the loss year fixed where it started) nothing was asked. The nets are the books'
sales and the T5 box 18 gains you named; a T3 box 21 gain, another box 18 gain or an FX gain
or loss on foreign cash on that year's return is in none of them, and changes the figure (with
a T3 gain of 30 that year carried back 10, and this year's loss can carry the other 30 back).
From this release, where the project year has a loss left to split (the balance carried in is
larger than the year's gain, or the year has a loss) and its carry-back depends on what that
year carried back, `tjs carryover` prints "can't tell", `tjs estimate` prints the
carry-forward as unknown and `tjs close-year` stops. The message gives the line for each
reading and the figure the nets alone give ("On these books' nets alone, the 60.00 you carried
into 2024 ... would mean 2023 carried back 40.00"). Look at that year's T1A and add the line
to taxjson.toml, such as `[carryover] carried_back = { 2023 = 40.00 }`. If it is the nets'
figure, every figure is the one v1.1.0 gave. A year with nothing left to split is not asked,
and no lock already written changes (TJ-4886).

What else changed with it:

- The answer is asked once. `tjs close-year` records it in the lock (`carry_back_stated`), and
  the next years' projects read it there; an entry in a later taxjson.toml that differs from
  the recorded answer is refused, naming both (correct the entry, or close that year again on
  the right one).
- A `carried_back` entry and a typed balance that don't add up on the books' nets were refused
  ("leaves 90.00 carried into 2024, but [estimate] other_losses says 60.00"). Both are your
  figures and both are now taken; `tjs carryover`, `tjs estimate` and `tjs close-year` print a
  warning that names the capital gain or loss those years' returns must have held outside the
  books for both to be right. Check the two figures against the returns when you see it.
- `tjs carryover --json` is `schema_version` 2 (it was 1). Its rows for a year with no lock
  show what the books fold, never a figure taken from the balance: the line "carried back at
  least ..." and the row's `carried_back_inferred` are gone (`by_books_nets` inside
  `carry_back_cant_tell` holds the nets' figure when you are asked). A script that read
  `carried_back_inferred` reads `carry_back_cant_tell` instead; one that checks the number
  accepts 2. One value changes its type: `carry_back_cant_tell.answered` holds, for a year you
  answered by target year, a table (`{ "2021": 40.0 }`) where it held an amount; a script that
  sums `answered` sums the table's values for such a year. `if_none` and `if_all` gain
  `carried_back_to` (the years this year's carry-back goes to in that reading), and the entry
  gains `books_to`. Every other key it had is where it was, with the meaning it had.

**Which claimed years an earlier carry-back went to can now stop the close (Canada).** This
applies to a project with `[carryover] claimed` amounts under two or more earlier years and a
year before the project year whose loss was carried back to them (rebuilt from the books,
recorded by its lock, or given in `[carryover] carried_back`). A T1A names the years a loss
goes back to, and `claimed` holds one total per year, so nothing said which year that
carry-back met: `tjs carryover` met the oldest first, and v1.1.0 printed and locked the
result. Where it makes no difference to this year, nothing changes. Where this year's
carry-back, the loss it carries forward or the years its own carry-back goes to would differ
had it gone to another of those years, `tjs carryover` now prints "can't tell", `tjs estimate`
prints the carry-forward as unknown and `tjs close-year` stops. The message gives a line for
every set of figures this year can have, the one v1.1.0 took first, and what each gives
(TJ-4882, TJ-5063):

    carried_back = { 2022 = { 2020 = 40.00 } }    (2022 carried 40.00 back to 2020: v1.1.0's reading)
    carried_back = { 2022 = { 2021 = 40.00 } }    (2022 carried 40.00 back to 2021)

Look at that year's T1A and add the line it matches under `[carryover]` in taxjson.toml (the
years and amounts the form names, if it is neither); then run the command again. With the
first line every figure is the one v1.1.0 gave; `{ 2022 = 0 }` says a year with no lock
carried nothing back. A plain total (`{ 2022 = 40.00 }`) says how much, not where: the
question stays until the years are given. No lock already written changes; if the T1A of a
year you closed says the loss went to a later year than the oldest, the years after it were
closed on the other reading: give the entry, run `tjs carryover` in each of them, and re-close
(`--force`) those whose figures differ.

**Two or more earlier years with no lock: you can be asked where v1.0.0 to v1.1.0 closed
unasked (Canada).** The question "did those years' returns carry a loss back" compared two
readings: none of them did, and all of them did as the books read. With two such years, one
that did and one that did not can leave this year another carry-back than both, and those
versions asked nothing and locked the figure the two readings shared. Every combination is
compared now. If `tjs carryover` asks in a project that closed before, answer from those
years' T1As; then, for a year already closed, compare its lock's `carried_back` and `closing`
with `tjs carryover` and re-close it (`--force`) if they differ. An entry you had given that
was noted as "no longer needed" is used now where it changes this year's figures (TJ-4882).

What else changed with it:

- `tjs close-year` records the years this year's carry-back goes to (`carried_back_to` in the
  lock) and your answers about earlier years (`carry_back_stated_to`); the next years'
  projects read them, so the question is asked once. A lock written before this release has
  neither and is read as a total met the oldest year first; a by-target entry for its year
  answers where the ledger asks.
- For this year's own T1A the oldest claimed year first is a proposal: `tjs carryover`, the
  estimate and `tjs close-year` print the split when there was a choice. To carry back to
  other years, say so before closing:
  `carried_back = { 2024 = { 2022 = 20.00, 2023 = 40.00 } }` (the amounts add up to the
  carry-back the ledger computes).
- `tjs handoff` notes when the part of this year's loss it compared a `claimed` entry with, or
  the prior record's own carry-back by year, is such a proposal.

#### FX on foreign cash: Kraken and stablecoin sends

- **FX-on-cash ledger v2, Kraken accounts with Hybrid Earn rows of US dollars, another foreign
  fiat currency or (Canada) a USD stablecoin** (TJ-4951): the `undeclared` problem for each
  `hybridearnwithdrawal` goes, and the statement balances include what is parked. **Asked of
  you:** remove every `.tt` `CASHMOVE` line you wrote for a Hybrid Earn row
  (`... -<amount> kept` for the way out, `... <amount> cost=...` or `own` / `spot` for the way
  back). Until then `tjs fx-cash --ledger v2` gives no figure for the year such a line is
  dated in and names each with its file and line; `tjs cash` no longer lists or counts it. A
  figure computed with those lines was computed on cash that left and came back at the costs
  the lines declared; without them the cash never left, so the year's FX gain or loss on cash
  can differ. A line of an earlier year does not stop the current one: a Warning names it.
  Removing it changes that earlier year's figure (and, where later years open from its close,
  the pool carried forward): compute that year again, and if it is filed see
  `tjs check-filed`. Where a line fits both a Hybrid Earn row and a real deposit or withdrawal
  of the same day and amount, the ledger takes neither reading and names the lines and both
  rows: keep the line for the real move with `row=<file:line>` after it (the row as the
  message names it, in double quotes where the file's name holds a space) and remove the
  others. `tjs t1135`'s cash rows read the same events.
- **FX-on-cash ledger v2, any Kraken account** (TJ-4951, TJ-5028): a statement balance (the
  reconciliation's STATEMENT column, a zero opening read from it, `tjs t1135`'s cash) can move
  where one wallet has several ledger rows in one second and the export lists its rows newest
  first, as Kraken's web export does. The balance is now the one after the second's last row
  (the export read from its last line up; rows that state fractions of a second in the order
  of those); it was the one after the row listed last. A reconcile gap that came from this
  goes; a year that reconciled only because two such balances were off by the same amount in
  opposite directions (a USDC-for-USD trade in a newest-first export) can show a gap now.
  Where the `balance` column chains a second's rows in another order than the export lists
  them in and only one balance beside the second holds that order, the file's order is read
  and the balance says so: in its reconcile gap line, or, when it reconciles, in a new Warning
  of `tjs fx-cash --ledger v2`
  (`... reconciles, and may not be the balance at the end of that day`). **Asked of you** only
  then: check that second's rows against Kraken's history; if the export lists them in an
  order they did not happen in, list them in it; if a row is missing, add the export that
  holds it; if the line says the export states no direction (exports pasted together out of
  order, a row moved), sort its rows by time. No gain figure is computed from a statement
  balance, but a year that was NOT COMPUTED for such a gap can become computed.
- **Kraken accounts whose Hybrid Earn deposits exceed the withdrawals before them** (TJ-4954):
  `tjs run` prints a new ATTENTION line per coin (`tjs run --strict` does not stop on it), and
  one more for a second of several rows whose order the `balance` column does not give. No
  books figure moves. In the FX-on-cash ledger v2 the excess of a foreign cash asset is a cash
  inflow of its own: by default a new `undeclared` problem
  (`came in ... add CASHMOVE DATE USD <excess> cost=<CAD> (or own / spot)`), where there was a
  reconcile gap before; with `fx_cash_inflow_cost = "spot"` it comes in at the day's rate and
  the figure includes it.
- **FX-on-cash ledger v2, Canadian projects with a crypto account whose sends.json decides a
  USD stablecoin send** (TJ-4953): the send's `undeclared` problem goes and the ledger counts
  it by the decision (`gift` / `payment`: a disposition at the day's rate; `self`: `kept`, out
  at its cost). A year that was NOT COMPUTED only for such sends becomes computed, with the
  gift's or payment's currency gain in the net: if you added `tjs crypto-sends`' stablecoin
  total to the figure by hand, take it out. **Asked of you** only where a `.tt` `CASHMOVE`
  line you wrote for the send contradicts the decision (`kept` or `own` for a gift or a
  payment; `spot` or `proceeds=` for `self`): the ledger now gives no figure until one of the
  two is changed; before, the line alone counted. A line of the same side still wins over the
  decision, so a year declared entirely by `.tt` lines that agree with the decisions does not
  move.
- **FX-on-cash ledger v2, Kraken accounts: balances and cash that move on a re-run** (TJ-5027,
  TJ-5032, TJ-5033, TJ-5224). After the upgrade `tjs run`, then `tjs fx-cash --ledger v2`:
  - **Statement balances** (the reconciliation's STATEMENT column, a zero opening read from
    it, `tjs t1135`'s cash) are the account's: every wallet of a currency added up, a wallet
    being its asset code and the export's `wallet` column, over every Kraken ledger export in
    the account's folder. What can move:
    - an asset in two wallets of the `wallet` column (spot and Earn): the balance is the sum,
      where it was the wallet of the last row;
    - several ledger exports: one balance per date for the account, where each export gave
      its own (gaps of the ledger against a partial balance go); the balances are at each
      year end and at the last day of the account's rows, no longer at each export's last
      day;
    - rows missing between two exports (the later one begins at another balance than the
      earlier one ended at): the year ends between them read the balance the later export
      begins at. A year that computed against the earlier export's stale balance is NOT
      COMPUTED now, with the gap;
    - a wallet whose first row begins at a balance other than 0 (its earlier rows are in no
      export): no balance of its currency before the year end just before that row, and a
      note. This reaches one export too: an export from 2025 with US dollars active in 2025
      and a USDC wallet first touched in 2026 that opens at 300 gave an opening balance at
      the end of 2024 that counted the 300; it gives none of that currency there now (the
      2025 year end and later are as they were). The ledger for 2025 then has no
      Kraken balance of that currency at the start of the year to set its opening against
      (a `CASHOPEN` line, or the export of the wallet's earlier rows, gives one). A wallet
      that opens at 0 changes nothing.
    A year that was NOT COMPUTED for a gap against a partial balance can compute now.
  - **Deposits and withdrawals.** Two of the same day, currency and amount that sit in two
    exports are two cash moves now, where one was dropped. The second is undeclared until a
    `.tt` `CASHMOVE` line says what it was: `tjs fx-cash --ledger v2` asks for it, and the
    year's FX gain or loss on cash can change. If the year is filed, see `tjs check-filed`.
  - **Transfers between the spot and the staking wallet** (ledger type `transfer`, subtype
    `spottostaking`, `stakingfromspot`, `stakingtospot`, `spotfromstaking`; TJ-5227) are no
    cash moves now: both wallets are the account's. The two undeclared moves per transfer go.
    **Asked of you:** remove the `.tt` `CASHMOVE` lines you wrote for them (one `-<amount>` and
    one `+<amount>` of the same day). Left in place, each is a cash move of its own, and the
    ledger's balance is off by it. A pair declared `own` or at matching cost and proceeds
    left the year's figure unchanged; any other declaration (`spot`, a `cost=` or
    `proceeds=` that do not match) made a gain or loss that goes with the lines: compute the
    year again, and if it is filed see `tjs check-filed`. Transfers to or from futures are
    cash moves as before.
  - **Hybrid Earn in overlapping exports.** What a row brought back beyond what was parked is
    one amount from every export; where two exports listed a second's rows in different
    orders and two undeclared moves were booked for one row, one is left.
  - **New, where an export is missing.** Cash moved to a wallet (an Earn allocation) whose
    row no export in the folder holds: the currency gets no ledger balance from that day on,
    and a note of `tjs fx-cash` names the row (for a foreign currency; for the project's own
    currency no note is shown yet). **Asked of you:** add the ledger export that holds the
    other wallet (one export of the whole ledger holds every wallet), or give the balance as
    a `CASHBAL` line in a `.tt` file.
- **A new refusal: one broker's id with two contents (Coinbase, Kraken)** (TJ-5034, TJ-5221).
  `tjs cash`, `tjs fx-cash --ledger v2`, `tjs t1135` (where it counts cash held outside
  Canada) and `tjs sum` with the ledger v2 stop (exit 2) when two exports of an account hold
  one Coinbase `ID` or Kraken `txid` on a cash row with another date, currency or amount in
  each: "the broker's id CB*** of one CASHMOVE is in two exports with different content", with
  both rows and the field. `tjs run` finishes and says it as an ATTENTION; `tjs run --strict`
  stops (exit 1), the checklist's run step lists it, and `tjs close-year` refuses the books
  until it is fixed (as for any open problem of the run). Up to this release both copies were
  booked. **Asked of you:** delete the wrong copy's row from its export, keeping both
  files (a file taken out takes its other rows with it: TJ-6289), then `tjs run`. A figure computed
  with both copies counted that deposit or withdrawal twice.

#### `.tt` files

**A `.tt` file converted from a book can move `tjs fx-cash` on a re-run, once you convert it
again** (TJ-5036). This concerns a project that reads a `.tt` file which
`taxjson-convert-tt book.json out.tt` wrote (or lines copied from `tjs events`) from a book
holding a crypto-for-crypto trade, a reward paid in a coin or a stablecoin, a fee an exchange
took in a coin, a broker's cash return of capital, or an IB trade whose commission was
refunded later. Such a file, written up to v1.1.0, reads those rows as ordinary cash lines
(or, the return of capital, as no cash). Nothing changes while you keep the file as it is: a
line without the new tokens reads as it always did. Convert the book again and the lines
carry `cash_leg=none`, `cash_leg=reward`, `cash_leg=cash` or `refunds=DATE:AMOUNT`; then
`tjs fx-cash` (both ledgers; the foreign-cash rows of `tjs t1135` with ledger v2) gives the
book's figures: no US dollars for an in-kind leg or reward, the return of capital's dollars
received, a refunded commission received on its own date. These tokens move no gain on a
security, no income figure and no row id; the dates a new conversion keeps can (below).

**`taxjson-convert-tt book.json out.tt` can now stop where it used to write a file**
(TJ-5036, TJ-5213). It refuses a row whose line would move other foreign cash than the row
does, naming the row, and writes nothing: a move in kind that `tjs run` booked (a row of type
`transfer_book_value` or `in_kind_…`, in a book under `work/`), a reward's INTEREST, FEE or
TAX row and a coin fee's INTEREST or FEE row, and a row whose dates no line says (it settles before the day it
trades or is paid, or more than 366 days after: fix the row's dates in the book). For a move
in kind, convert the account's parsed book instead of the run's, and keep the move's `INKIND`
line or transfer settings in the project.

**`settled=` and row ids** (TJ-5211, TJ-5213). A row that settles after the date its line
carries (an income, tax, interest or fee row paid one day and settled later; a trade
converted with `--date-basis trade`) is now written with `settled=YYYY-MM-DD`, and reads back
with its settlement date: `tjs fx-cash` walks its cash on that day (a dividend paid on Dec 31
and settled on Jan 2 moves from the earlier year's ledger to the later one's, at that day's
rate), and `tjs t1135`'s cash rows follow. The settlement date is part of a row's id, so such
a line has another id than the line an older release wrote for the same row: if a project
reads both an old converted file and a new one of the same book, those rows are no longer
recognised as the same row. The same holds for `traded=YYYY-MM-DD`, which a trade converted
with `--date-basis settle` (Canada's default) now ends with when it settled after it traded:
that is most trades of a converted book, so a file converted before this release and one
converted now share almost no trade ids.

**Replace the old converted file; never keep it beside the new one** (TJ-5214). With both in
an account's folder the run books those trades twice, and its duplicate-rows ATTENTION no
longer names them: it lists only the rows the two files still share (with two old files it
named every row). Delete the old file when you add the new one, then run again.

**A project rebuilt from the new file is not figure-for-figure the one built from the old
file** (TJ-5213). The old settle-basis file gave every trade its settlement date as its trade
date; the new one gives the real trade date. The tax year, the proceeds, the costs and the
settled cash are the same. What reads a trade date can differ: a holding period (a day or two
longer, as the book's own), the order of two trades that settle on one day (it now follows
their trade dates, as in the book, which decides which of them a same-day rule sees first),
and `tjs t1135`'s cash on trade dates. These are the book's figures; the old file's were the
approximation. Lines without a token, and every file you wrote by hand, keep their ids and
their figures.

**`tjs events` marks rows that are not `.tt` rows** (TJ-5212, TJ-5213). The line of a move in
kind the run booked, of a reward's INTEREST, FEE or TAX row or a coin fee's INTEREST or FEE
row, or of a row that
settles before the day it trades or is paid, ends with `not_tt=in_kind`, `not_tt=cash_leg` or
`not_tt=dates`. A script that reads the view's text sees one more token on those lines
(`--json` is unchanged); pasted into a `.tt` file the line is refused, saying why.

**New `.tt` tokens** (TJ-5036, TJ-5211, TJ-5213). `settled=YYYY-MM-DD`, `traded=YYYY-MM-DD`,
`cash_leg=none|reward|cash` and `refunds=DATE:AMOUNT[;DATE:AMOUNT]` (docs/settings.md, ".tt
files"). An older taxjson refuses a line that carries one ("unknown .tt token" or an
unexpected trailing token): a file written by this release is read by this release or a
later one.

#### `tjs t1135` (Canada): a security's country from its issuer

**`tjs t1135`: countries and verdicts can move (Canada).** A security's country now comes from
its issuer where the books say who that is (TJ-4957). After upgrading, run `tjs run` (the
Interactive Brokers reader now stamps the ISIN on every share row, so the books must be
rebuilt), then `tjs t1135 --details`, and compare with the report you last kept:

- **Rows that appear.** A share on a Canadian listing whose ISIN is another country's is now on
  the form under that country (it was left off, with a warning or a NOT RESOLVED verdict). The
  maximum total cost rises by its cost, and a "no T1135 required" can become FILING REQUIRED.
- **Rows that leave.** A share on a foreign listing whose ISIN is Canadian is no longer foreign
  property. The maximum falls, and FILING REQUIRED can become "no T1135 required". If the
  account's `custodian_country` is outside Canada it becomes a category 6 row under the
  custodian's country instead.
- **Rows that change country.** A US-listed share with another country's ISIN (CYM, IRL, NLD,
  BMU) moves from USA to that country: the per-country table changes, the total does not.
- **What to check.** `--details` lists each of these under "COUNTED BY THE ISIN, NOT THE
  LISTING" with its cost. An ISIN says where the issuer is registered; the form asks for its
  country of residence. Where you know they differ, add `T1135 SYMBOL COUNTRY` to ticker.map
  (`CA` for not foreign property). The CRA's T1135 guidance says how residence is decided;
  taxjson gives no tax advice.
- **Lines you already have.** Every `T1135` line still wins. One thing changed: a line now
  covers its security on both sides of a ticker change, so a line on the new ticker also
  decides the months under the old one (the report used to count those by the old listing), and
  a line on an old ticker no longer reaches a merger partner's shares or the same ticker bought
  again later. If a year's figures move for a renamed holding, that is why (TJ-4964, TJ-5048,
  TJ-5049).
- **Options.** A listed option whose listing and share disagree (a US-listed option on a share
  whose ISIN is Canadian; a Montreal-listed one on a foreign issuer's share) can now turn a
  firm verdict into NOT RESOLVED, with the two `T1135` lines on the contract that settle it
  (TJ-4963).
- **New `! ` lines.** "N countries assumed from the listing (no ISIN)": informational, and
  usual in a project of brokers whose exports carry no ISIN. "N to review for the country": a
  depositary receipt, an ISIN prefix that is no country's, sources that disagree, or an earlier
  holding's ISIN of another foreign country; the checklist's t1135 step needs attention until a
  `T1135` line settles each.
- **A ticker bought again.** A security sold out everywhere and bought again later is counted
  by its listing (`assumed`), not by the earlier holding's ISIN; where that ISIN says otherwise
  on being foreign property the verdict is NOT RESOLVED until `T1135 SYMBOL COUNTRY` or
  `T1135 SYMBOL CA` is in ticker.map. A registered account that held the security before the
  taxable accounts bought it is such an earlier holding too: its ISIN is read for them only
  from its rows dated while they hold the security (TJ-5106).
- **Canadian depositary receipts (CDRs).** A receipt that is Canadian by its own ISIN is still
  off the form as counted, and the test is now worked out with it counted too: a large holding
  of them turns "no T1135 required" into NOT RESOLVED until `T1135 SYMBOL COUNTRY` (the country
  of the company behind it) or `T1135 SYMBOL CA` is in ticker.map (TJ-5105).
- **`--json`: `schema_version` 2.** A script that read version 1 changes as follows.
  `deferred_wash_not_in_cost` (always `{}`) and `full_history_wash` (always true) are removed:
  drop the reads. `canadian_issuer_symbols`, `foreign_issuer_symbols` and
  `foreign_issuer_countries` are removed (no symbol is counted against its ISIN): read
  `listing_overruled_symbols` for the names and `country_decisions` for each one's `country`,
  `listing_country`, `country_source` and cost. `classification_conflicts` entries now carry
  `kind` and `countries`; the version 1 kinds (an ISIN against a listing) and their
  `lines.as_counted` / `lines.other` no longer exist: a country-only entry carries
  `lines.choices`, a total-affecting one `lines.foreign` / `lines.not_foreign` as before, and
  `issuer_country` is filled only for an option's entry. A row's `country` can be `??` for a
  share named for review. Keys added: each row's `country_source` (and
  `country_source_account`, `country_learned_accounts`, `isin_country_code`, `country_line`,
  `country_review`, `country_earlier`), `country_decisions` (with `country_earlier`),
  `assumed_symbols`, `assumed_foreign_cost`, `assumed_not_foreign_cost`,
  `listing_overruled_symbols`, `country_review` (the reason `earlier_country` with `earlier`),
  `country_review_symbols`.
- **A previous year.** A closed year's report is not rewritten. If the comparison shows a
  holding that should have been on an earlier year's form, that is a question for the CRA's
  guidance or a tax professional.

#### Figures that move: the engines and the brokers' rows

- **Interactive Brokers, a return of capital and the listing held** (TJ-5011, TJ-5201,
  TJ-5202, TJ-5203). Two figures can move on a re-run:
  - a return of capital that was moved off the listing its ISIN names onto a listing the
    statement's own rows show was not held that day and no other statement of the broker
    account leaves room for (a Canadian-ISIN payment in January, the statement's only trades
    of the ticker a US-line purchase in February) now stays on the ISIN's listing. Before, it
    was a capital gain on the empty US line; now it reduces the cost of the ISIN's listing
    where the account's other exports hold it (no gain), or is a gain there where they do not.
    Either way the run says it (below);
  - one dividend or return of capital that two overlapping statements both hold, put on two
    listings, was booked twice. It is booked once, with
    `Warning: One payment in two exports: …`; where nothing says which listing is right the
    run stops, naming both files and lines, until one statement of the account that holds the
    trades behind both placings replaces them.
  And a re-run now says, for a return of capital on a listing no dated row of its statement
  shows held that day while the account's exports name another listing of the ticker:
  `Warning: Undated listing: return of capital DATE on SYN.TO may belong to SYN.US`, with the
  account, file and line, what the books did with it and what to do, after the cross-account
  pass and again in the closing list. `tjs run --strict` (CI, cron) now stops on it, with
  `--account` too, and `tjs checklist` lists it under run-clean, until the account has a
  statement that holds its Open Positions section, or every trade of the ticker from before
  the holding's purchase, in place of the split exports, or ticker.map has the `TOBASE` line
  the Warning names (when the two listings are one security). The report's DIAGNOSTICS note
  for split exports reads "the account's other exports name more than one listing of the
  ticker (SYN.TO, SYN.US) with no dates this statement can use, so the account may have held
  SYN.US that day instead" (it said "the account held more than one listing of the ticker
  that day"): a script that matched the old words must match the new ones.
- **US, a §355 spin-off (`tax_free_355`) with a record date on a holding in fractions of a
  share** (TJ-4988). When the count the broker paid on equals the whole holding on the pay
  date and the shares held before the record date are within one share of that count, every
  lot now gives up its part of the basis; before, only the lots bought before the record date
  did. What moves: the parent lots' basis (30 and 60 become 36 and 54 in the 0.4 + 0.6 case),
  the spun-off shares' lots (one per parent lot, each with its own date, so their holding
  periods), and the gain and term of a later part sale of the parent or the new shares. The
  basis in total is unchanged. When the count is a whole number the run adds the ATTENTION
  line (the count could be either holding, rounded): check the lots against the Form 8937. A
  count within one share of both holdings gets the same line and figures. Whole-share holdings
  are not affected. Re-run and compare `tjs sum`; a closed year is not rewritten.
- **Canada, a return of capital on a holding of fewer than 0.000001 units that still has its
  cost** (TJ-5001). The distribution now lowers the ACB when it leaves the holding some cost
  (half a cent or more). Before, it was a deemed gain in the year received and the later sale
  had a loss of the same amount. What moves: that gain leaves the year of the distribution;
  the later sale's gain rises by the same amount in its year. If the earlier year is filed
  with the deemed gain, it needs an adjustment. A distribution of the holding's whole cost or
  more is booked as before (no figure moves), with a new warning text and record note. A WASH_
  adjustment, the s.53(1)(f) cut and the s.40(3) reset on such a holding follow the same test,
  and a holding of exactly 0.000001 units counts as held whatever its cost (it shows in the
  inventory). Holdings above the tolerance are not affected.
- **Split-fill marks and row ids** (TJ-5038). A row that was marked ` [fill #2]` (or #3 …)
  only because an earlier row of its file had the same date, time, symbol, quantity, price,
  amount and account, while its description, currency, settlement date, type or gross amount
  differed, loses the mark: its description and its row id change. Rows identical in all of
  those keep their marks and ids. For whom: any importer and `.tt` files; most often two
  same-day dividends or fees of one amount with different descriptions, two fills a broker
  describes differently, or two Questrade journals of one security on one day whose book
  values differ (the arriving legs). What moves: where overlapping exports had booked such a
  row twice, the duplicate goes (holdings and ACB fall by that trade; income by a doubled
  dividend). What it asks of you: anything you saved against the old row id of such a row (a
  loss override, a note keyed to the row) no longer matches it and is entered again against
  the new id; re-run and compare `tjs sum`. In a generic export listed newest first, the mark
  of two fully identical rows may sit on the other row than before: the ids are the same pair.
- **Generic importer, a mapping whose `[formats] date` has a clock** (TJ-5018). Transfer,
  dividend, payment-in-lieu, tax, interest and fee rows now carry the time of their cell, not
  09:30:00. Their row ids change with the time: re-enter anything saved against the old id of
  such a row. What moves, and for whom: only a mapping with `settle_on_trade_date = true`,
  where a transfer in or out now falls among the day's trades at its time. Example: 10 units
  held at 100, 10 more bought at noon for 200, 10 moved in kind to a registered account at
  15:59 at a value of 200: the gain was 100 with 10 left at 200, and is 50 with 10 left at
  150; units bought and moved out whole the same day no longer show as a sale with no
  purchase. In `tjs fx-cash`, the order of a day's foreign cash follows the times. Under the
  default settlement, and for a move between two taxable accounts, no figure moves. A return
  of capital or `adjust` row stays at 09:30:00: no figure of theirs changes. Mappings with a
  date-only format are not affected.
- **Generic importer, a rename row with 0 in the ratio cell** (TJ-5019). The file is now
  refused, naming the line; before, the rename was booked at 1-for-1. Blank the cell for a
  plain rename or write the real ratio. No figure changes where the 0 stood for "no ratio";
  where it hid a real ratio, the books were wrong before and the fix is the ratio.
- **A futures option written with `/` or `\` follows its future's ticker.map rename**
  (TJ-5037; only for a project with such a line). A futures option written with `/` or `\`
  whose future has a ticker.map rename in the same spelling (`GLOBAL /QZ.US /QX.US`) now
  follows the rule: after `tjs run` its rows are under the mapped root, joined with the mapped
  contract's rows, and its gains and holdings move there. Nothing to do.
- **Cash in lieu of a fraction paid on two days is sold on each day** (TJ-5057). **What moves,
  and for whom:** only where one account holds a spin-off or a share-for-share merger in two
  broker accounts that paid their cash in lieu on different days, or one RBC or Questrade
  account shows two payments for the event on two days. The one sale of the fraction becomes
  one sale per day: the total gain on the fraction is the same, but the part paid later moves
  to its own day. When the days are in two tax years, that part's gain (Schedule 3 / the gains
  report) and its cash (the foreign-cash ledger) move from the earlier year to the later one. A
  closed year whose books held such an event will show a changed figure in `tjs check-filed`. A
  payment the broker reversed and made again does not move: it keeps the reversed payment's
  day. Nothing to enter: the election and its allocated cost stand.
- **A snapshot after a rename no longer counts an exercised option's premium twice** (TJ-5005).
  **What moves, and for whom:** only if an account's books hold an option exercised or assigned
  into shares under a ticker that was then renamed, and an `OPENING` snapshot of the new ticker
  that replaces those shares' row. The option's premium was booked a second time, as a loss on
  the option (or in the cost of a trade of the old ticker within 7 days); it is now counted
  once, in the snapshot's cost, and the year's gain rises by the premium (falls, for a written
  option's premium received), in Canada and the US. If the run cannot tell that the replaced
  row is the delivery it says so and books as before: follow the warning (it names the row to
  mark, or the option to rewrite).
- **A new warning for an option exercise row that carries an amount and is booked as delivered
  into an `OPENING` snapshot** (TJ-5005's review). If `tjs run` prints "...: the exercise or
  assignment row of ... carries ... and is booked as DELIVERED", the amount on that row is in
  no gain. **What moves:** where the snapshot is of the underlying's own ticker, nothing (such
  a row was booked as delivered before). Where it is of the ticker the underlying was renamed
  to and a replaced row is the delivery (marked `ASSIGN`, or at the strike), such a row was
  booked as cash-settled, as every exercise on that path was (the item above), and is now
  booked as delivered: its premium is in the snapshot's cost once and the year's gain moves as
  the item above says. **What to do:** if shares were delivered, write the row with no amount
  (a charge or cash in lieu as a row of its own); if it was settled in cash, write it as a
  closing `BUYSELL` of the option at the settlement amount (then its gain or loss appears, and
  the year's gain moves by it).
- **Option gains move where a `RENAME` line renamed a ticker you held options on** (TJ-5008).
  The line now moves each open contract on the old ticker to the new one. **What moves:** in
  Canada, a contract bought under the old ticker and closed under the new one reports its real
  gain or loss (proceeds less the premium paid) where it reported the whole proceeds as a
  written premium; a written contract bought back under the new ticker likewise. In the US, the
  close books its gain or loss where it booked none. The holdings no longer list the old
  contract and an opposite position in the new one, and the "expired … but the books still
  hold" warnings for the pair go away. **Who:** a project with a dated `RENAME` (a `.tt` line
  or the legacy ticker.map line) of a ticker whose options an account held on the date, unless
  each contract already had a `.tt` `SPLIT` line of its own. **To do:** re-run; compare the
  year's option gains before filing; a closed year whose figures change shows in
  `tjs check-filed`. An account that held only open contracts no longer gets "RENAME … books
  nothing", so `tjs run --strict` no longer stops on it.
- **`late=fold` now also re-books late option rows in an account that held only option
  contracts on the old ticker** (TJ-5008). Such an account now carries the rename, so the
  event's `late=fold` applies to its later rows under the old root (shares and options) where
  they were kept as the old ticker and listed as undeclared. **What moves:** those rows'
  positions and gains move from OLD to NEW. **Who:** an account with an option on OLD open at
  the rename date, no OLD shares, and trades under the old root after it, in a project whose
  line says `late=fold`. An account whose contracts were all closed or expired before the date
  is unchanged. **To do:** if those later rows are another company's, give the account its own
  line with `late=separate`.
- **Rows under the old symbol of a contract still held no longer wait for `late=`** (TJ-5008).
  While units the change moved are left in an account, every later row under that contract's
  old symbol (a sale, an expiry, an assignment, an addition) is booked as the new contract.
  **What moves:** for a close of what was held, nothing against 1.1.0 (1.1.0 kept both the
  contract and its close on OLD and reported the same gain); the "N trade(s) in OLD after its
  rename" ATTENTION line and the `tjs renames` late entry for it are gone, so
  `tjs run --strict` no longer stops there. With `late=fold` the gain is now right where 1.1.0
  moved the close to NEW and left the contract on OLD (Canada: the whole proceeds as premium;
  US: no gain). An addition under the old symbol and its later close now sit on the new
  contract, the same figures as 1.1.0 gave on the old one. A close of more than is held books
  its excess as a written position on the new contract (1.1.0: on the old one, the same gain),
  with a new Warning. `tjs renames --json` events gain a `booked_as_new` list (no key changed).
- **Year-end positions on the non-default `tax_date` can gain or lose rows** (TJ-4984). **What
  moves:** in a US project with `tax_date = "settle"`, the year-end lots, the per-lot detail of
  a closed year and the disallowed losses carried into the next year (`tjs edge-cases`) now
  include a row traded after a January-settling sale and settled by December 31; in a Canadian
  project with `tax_date = "trade"`, the denied losses carried into the next year no longer
  count units sold in December whose sale settled after a January row, and count a December
  purchase or denied loss that settled after one. No gain or loss of any year changes. A
  position whose own rows cross the two date orders gets a new Warning on the run's console;
  `tjs run --strict` stops on it and `tjs checklist` shows its run step as needing attention
  until the position's dates are corrected. **Who:** only projects that set the non-default
  `tax_date` and have late-December rows whose trade and settlement order differ. **To do:**
  re-run; a US year already closed on `tax_date = "settle"` keeps the lots it recorded until it
  is closed again (`tjs unclose-year`, then `tjs close-year`).

#### Futures

- **A future written `/` or `\` is `F:`: its pool merges with the broker's, its rows' ids
  change** (TJ-5150, TJ-5160). Every symbol you write with a futures prefix (`/QZM26.US`,
  `\QZM26.US`, an option on such a future) is now read as the `F:` spelling the broker parsers
  write: in `.tt` lines, `ticker.map` and `tobase.map` lines (every keyword), holdings files,
  `ALLOWLOSS` lines, slips, `--filed-dispositions`, command arguments and the rows of a JSON
  book given to a stand-alone tool (`taxjson-gains book.json` …). What a re-run changes:
  - A `/` or `\` `.tt` line and the export's `F:` rows of the same contract are one pool: the
    gains, the deferrals and the positions of that contract can move (a `.tt` sale of an
    exported long position was an opening short of its own pool; it now closes the long and
    realizes the gain). `tjs trades` and `tjs sanity` show one `F:` symbol.
  - Those rows' ids change: a row's id hashes its symbol, and the `F:` spelling is hashed. An
    `F:` row keeps its id, and so does a JSON book's row that states its `id`; a JSON row
    without one gets the id of its `F:` spelling. Two `.tt` lines that differ only in the
    prefix (`/QZM26.US` and `F:QZM26.US`, all else equal) are now identical lines: in one file
    both are booked, the second marked `[fill #2]`; in two files both are booked with an
    ATTENTION line, as two identical lines always were. Delete one if it is one trade typed
    twice. A `.tt` line that repeats an exported `F:` row is now warned about, as any hand copy
    of an exported row is.
  - A ticker.map line written `/` now applies to the `F:` rows. If your map has two lines for
    one future in two spellings (`MULT /QZ 50` and `MULT F:QZ 50`, `GLOBAL /QZ.US …` and
    `GLOBAL F:QZ.US …`), they are one rule: the same value is fine, two values stop `tjs run`,
    naming the second line (keep one).
  - A year closed with such rows: its record (filed/YEAR.json) is read as the books spell it
    now, so the next year's `tjs handoff` compares one `F:` contract (a contract the record
    holds under both spellings is one position, its quantities summed): no re-close for the
    hand-off. If the merge moves the closed year's figures, every full `tjs run` and
    `tjs check-filed` (exit 1) say `filed YEAR DRIFTED vs YEAR.json` with the moved totals and
    form lines. Nothing is dropped silently. Review the drift; then amend the return or
    re-close the year (`tjs close-year --force` in its project).
  - A workaround line you added for the two spellings now names one symbol twice: a
    `GLOBAL /QZM26.US F:QZM26.US` line warns on every `tjs run`
    (`ticker.map:N: GLOBAL renames a symbol to itself (no effect): '…' — skipping`), a
    `DISTINCT /QZM26.US F:QZM26.US` one likewise (`DISTINCT pairs a symbol with itself`), and a
    `.tt` `RENAME <date> /QZM26.US F:QZM26.US` is not booked (a note: both are `F:QZM26.US` in
    the books). Delete the line.
  - A futures symbol that names no contract once read `F:` (`//QZM26.US`, `/F:QZM26.US`,
    `/.US`) is refused, naming the line and the spelling to write; it was booked as a pool of
    its own (`F:/QZM26.US` …).
  - An `ALLOWLOSS` line written `/` names the `F:` sale; one that no longer matches a denied
    loss (the merged pool denies another) stops the run, naming the line, as before.
- **A futures contract bought on a `.tt` line whose total is negative: its gain changes sign in
  the base-currency figures** (TJ-5162). A futures BUY's total written as the cash paid out
  (`... F:SAMPLM6.US 2 USD 300 -60000 0 x100`), or a short's cover written so, was booked as a
  credit when the contract was put on its settled P/L: `tjs gains` showed the trade's real gain
  or loss, while `tjs sum`, the `.sum` reports, Schedule 3 (US: the realized totals),
  `tjs audit` and `tjs fx-cash` showed proceeds plus cost. Either sign is now the cost in every
  figure. **What moves:** after `tjs run`, the realized gain of each such contract in those
  views, by twice the buy's total. `tjs gains` does not move. **What to do:** run `tjs run`; if
  a year holding such a line is closed, `tjs check-filed` there reports the drift, and whether
  to amend is a question for the CRA or IRS guidance or a tax professional. A `.tt` file that
  `taxjson-convert-tt` wrote from a JSON book of raw fills can hold such lines; they read
  correctly now.
- **A settled futures `.tt` file written by an older `taxjson-convert-tt` may be refused**
  (TJ-5162). A file of `type=futures_settlement` lines written from a base-currency book
  (`work/<account>_base.json`) whose futures buy was in the cash sign holds the wrong gain. Its
  opening line (`settle=LO,…` or a cover's `settle=SC,…` with negative money at a price
  above 0) is now refused, naming the file and line. **What to do:** run `tjs run` on the
  source (the export or the hand-written `.tt` file) and write the settled file again from the
  new book. A file that holds only the closing lines of such a contract (its opening in another
  file) cannot be told apart and is read as written: write it again too.
- **A futures `.tt` line at a negative price needs its contract size and its signed total**
  (TJ-5162). It is read only with `x<size>` after the fee and a total of qty × price × size +
  fee (a buy: money received, a negative total) or − fee (a sale: money paid, a negative
  total), within 1% and of that sign. A line without the size, with a total of the other sign
  or of another size, and a futures buy with price 0 and a negative total, are refused, naming
  the file and line (they were booked as written). **What to do:** `tjs check-tt` lists them;
  write the total the message gives.

#### The year end: `tjs close-year` and `tjs handoff`

- **`tjs handoff` compares the Dec 30 and Dec 31 sales and income to the cent, and a close-year
  lock records more of each December and January row** (TJ-5065, TJ-5066, TJ-5180, TJ-5181,
  TJ-5183, TJ-5185, TJ-5186). `tjs close-year` now writes, for each row of the lock's
  `boundary_rows`, `income` (the amount the income report counts: a dividend's gross) and the
  amounts as the broker stated them, each in its own currency: `native_currency`,
  `native_income`, and `native_net` or, for a dividend with tax withheld in TAX rows,
  `native_withheld` ({currency: amount}), or `native_withheld_day` where two or more dividends
  of the security share the day's TAX rows; none of these for a crypto row taxjson priced. No
  field changes meaning and no `schema_version` moves (the lock's stays 2, `record_version` 2,
  `tjs handoff --json` 1); handoff's `boundary` items gain `income`, `recorded_income`,
  `income_difference` and, for a row in another currency, `currency`, `native_income`,
  `recorded_native_income`, `native_income_difference`, `native_amount`,
  `recorded_native_amount`, `native_difference`, and `withheld`, `recorded_withheld`,
  `withheld_difference`; a re-dated, re-counted or re-spelled item `changed`, `recorded_date`,
  `quantity`, `recorded_quantity`, `recorded_symbol`; `difference` is still the base net (it
  includes any move of the rate). **What moves:** `tjs handoff` can report a correction it
  passed before (under 0.5%, a dividend's gross or withholding split anew, a row the broker
  removed), and stops reporting a converted row whose amount moved only with a refreshed
  exchange rate. `tjs close-year` refuses when `work/<account>_raw.json` is missing: run
  `tjs run` first. **An older lock** (closed by v1.1.0 or an older taxjson) has none of the new
  fields: its rows are compared as before, at the converted net within 0.5%, and a note says
  so. To compare them to the cent, re-close that year with this release (`tjs check-filed` in
  its project, then `tjs close-year --force`), then run `tjs handoff` again. No figure moves.
- **`tjs handoff` no longer reports another account's sale as a double** (TJ-5067): nothing to
  do.

#### Rates files

- **A rates file with a row dated on a day that does not exist, or whose rate is not a plain
  decimal number, stops the command** (TJ-5045, TJ-5046). **What is asked, and of whom:** only
  if you edited `work/to_base.csv` or a `--rates` file by hand and left such a row (a rate with
  an underscore, a decimal comma or letters; a date such as `2025-02-30`). A file that loaded
  before with "warning: skipped N malformed FX rate line(s)" for a bad rate now stops instead:
  `tjs run`, `tjs crypto-sends` and the views that read the rates print "rates file ..., line
  N: ... is not a plain decimal number" (or "is not a day of the calendar") and exit. Correct
  or delete the line, or `tjs run` to rebuild the file. A line that is no row at all (a header,
  a comma-separated line) is skipped as before. **What moves:** once the line is corrected, the
  rows of its day convert at its own rate, not at the earlier day's that stood in while it was
  skipped. A crypto gift or payment that `tjs crypto-sends` valued from such a line (at 100
  times the rate for `1_35`, or at the rate of a `2025-02-30` line for the days after it) was
  written to `crypto_sends.tt` with that value and stays as written: check those lines.

#### Planning views

- **`tjs div-estimate`: a renamed company whose old ticker was used again moves** (TJ-5052).
  The holdings of another security under the old ticker after the rename were read as the
  renamed company's, so its row could read irregular (a quarterly date passed "with the shares
  held and no payment"), and its window amount fell. The row and the estimate's totals for
  that company can change; nothing else does.
- **Canada, planning views: a holding a rename merged on one trade date can show a later
  TX_ADD** (TJ-2722). Two holdings bought on the same trade date and merged by a rename now
  show the later settlement date (it showed the target's own, which could be the earlier), so
  `tjs harvest`'s TX_ADD and a loss's clear date can move a few days later for such a holding.
  Gains and every filed figure are unchanged.

#### Scripts and the stand-alone tools

- **`taxjson-wash-radar` and `taxjson-harvest` run on their own refuse inputs they misread**
  (TJ-5068, TJ-5054, TJ-5055). The radar refuses a book in another currency than the return's
  (convert it first with `taxjson-convert-currency --to CAD --rates FILE`, or `--to USD` in a
  US return, or pass the converted `work/<account>_base.json`); harvest refuses a file with no
  `inventory` list (pass the gains files), a file named twice (name each once), two books of
  one account (pass its `_gains_wash.json`, else its `_gains.json`) and the run's
  `_raw_gains.json` / `_raw_base_gains.json`. A script that globbed `work/*gains*.json` into
  harvest now stops: name one book per account. `tjs wash-radar` and `tjs harvest` pass the
  right files and are unchanged.
- **`taxjson-convert-tt` on a JSON book: a book it cannot read exits 2** (TJ-5035, TJ-5154;
  only for a script that runs `taxjson-convert-tt` on a JSON book). A book that is not UTF-8,
  or not valid JSON, now exits 2, the code docs/commands.md's exit table gives an input that
  cannot be read; it exited 1. A .tt line or a JSON row the tool cannot convert still exits 1.
  A script that treated 1 as "unreadable book": test for 2. `tjs run` never runs it on a JSON
  book.
- **`tjs fx-cash` and two stand-alone tools exit 2, not 1, for a refused rates file** (TJ-5045,
  TJ-5046; `taxjson-convert-currency`, `taxjson-merge2`): a script that tests for exit 1 there
  needs the new code. `tjs div-estimate` prints the one `Error:` line where it printed a
  traceback.

### v1.1.0

- **`tjs div-estimate`: a payer with too short a history is projected quarterly, shown as
  assumed, and the estimate's totals move.** A payer with a single payment in the books was
  estimated at one payment a year (pro rata from its 12-month amount per share), and two
  payments six months apart read as semi-annual even when you did not hold the shares on
  the quarterly date between them. Such a payer (one to three payments on quarterly dates,
  the latest in the last 12 months) is now projected every quarter at its latest per-share
  amount, until the books contradict it: a quarterly date with no payment of any kind that
  passed while the books show the shares held, or an overdue date nothing in the books
  explains. The row shows `quarterly?` under FREQ and stays under "payer(s) to check";
  `--details` says "assumed quarterly: N payment(s) in the books, none contradicts it", and
  "the books of ACCOUNT end YYYY-MM-DD: later dates not checked" where an export is older
  than the date asked about (one such date: a missing payment; two: not assumed); `--json`
  rows gain `frequency_assumed` (true or false; `schema_version` stays 1, no key changed).
  **What moves:** "Next N months", "Rest of tax year" and the withholding totals rise where
  you hold such payers (up to four times the old figure for a single payment). A payer that
  really pays once or twice a year, or whose only payment was a special dividend, is
  over-projected until its next payment or a passed quarterly date shows it. A payer whose
  history shows its schedule (four quarterly payments, twelve monthly, two a year apart) is
  projected as before. Nothing to do; these are planning numbers, and no filed figure reads
  them.
- **taxjson.toml gains a "Views" group** (TJ-4975). The template has a new `[settings]` key,
  `benchmark` (the symbol `tjs technicals` measures beta and alpha against). Until
  `tjs format --write` adds its commented-out line, `tjs format --check` reports your
  taxjson.toml as not formatted. Only comments change and no figure moves. Setting the key is
  no run input either: the books stay fresh, a closed year's `tjs check-filed` stays OK, and
  `tjs checklist` keeps its verdicts. Without the key, `tjs technicals` leaves beta and alpha
  blank and says so in one `Info:` line.
- **`tjs run` on a book with many written options is several times faster** (TJ-4977 to
  TJ-4982): no figure moves, and nothing is asked of you.

### v1.0.1

- **Code of your own that imports taxjson's modules** (a script, a notebook; not `tjs`,
  which is unchanged): the old import paths v1.0.0 still kept are gone. `taxjson.lib.core`
  and `taxjson.lib.phantom_holdings` no longer exist, `taxjson.lib.missing_history` no longer
  has its old names (`detect_phantoms`, `load_phantoms`, `PhantomCandidate`, ...), and
  `taxjson.lib.income_dating` no longer re-exports the names of
  `taxjson.characterize.income_dating`. Import each name from the module that defines it
  (the CHANGELOG lists them;
  [troubleshooting](troubleshooting.md#modulenotfounderror-no-module-named-taxjsonlibcore-or-taxjsonlibphantom_holdings-or-importerror-cannot-import-name-is_canadian_issuer-from-taxjsonlibincome_dating-or-detect_phantoms-from-taxjsonlibmissing_history-in-a-script-of-your-own-after-an-upgrade)),
  or better, run `tjs` and read its `--json`, which a release keeps: the import paths are
  internal ([What 1.0.0 keeps](#what-100-keeps)). A plugin reads the core through
  `src/taxjson/pipeline/plugin_api.py`. No figure moves.
- **Exit codes with a closed or full standard stream** (TJ-4831). A command started with
  stdout closed (`>&-`) exits as with `>/dev/null` (several exited 1 with a traceback).
  `tjs run` with stdout on a full disk or device runs to its end and exits 2 with one
  `cannot write the output: No space left on device` line (it exited 120, its books not
  built). A command whose stdout a full disk refused exits 2 when it would have exited 0,
  else with its own exit, and says the lost output either way (after a tool's finding, exit
  1, it exited 2; after a refusal it did not say it). With stderr on a full disk a command
  exits as it does with stderr writable, its messages lost (some exited 120, every exit-1
  refusal among them). **What it asks of you:** a script that tested for 120 in these
  cases, or for 2 after a finding, tests for the command's own exit.
- **taxjson-fetch runs only at the core's own version** (TJ-2554). The installer upgrades
  both together ([How to upgrade](#how-to-upgrade)). If `tjs fetch` says
  `taxjson-fetch … is installed with taxjson …: the two are released together and run only at
  the same version, so it is not loaded`, one of the two was upgraded alone: re-run the
  installer, or, from a checkout, `pip install --no-deps -e packages/taxjson-fetch` into
  taxjson's own environment after the core, from the same checkout. `tjs fetch --list` lists
  it as not loaded, and its `--json` carries a `not_loaded` list then (an added key;
  `schema_version` stays 1). Another broker's fetcher plugin is not held to it.

### v1.0.0

Everything since v0.41.0 (there was no v0.42.0), as one upgrade: what 1.0.0 keeps from now
on, what to do first, the commands that now stop where they went on, the figures a re-run
moves (Canada and the brokers' rows, the cents, the US engine), what changes for a script, and
what needs nothing.

#### What 1.0.0 keeps

From 1.0.0 these stay as they are; one that has to change is listed on this page, in the
release that changes it, with what to do:

- the `tjs` commands and their flags ([commands.md](commands.md));
- the `taxjson.toml` keys and the project files ([settings.md](settings.md));
- the `--json` shapes: from 1.0.0 every `--json` output carries a `schema_version`, and a
  shape that changes raises it, with a line here;
- the exit codes ([commands.md](commands.md));
- the files a program or a person keeps reading from one release to the next: the
  `filed/<year>.json` locks; what `tjs form-export` writes (`--out`, `--csv`); the copies in
  the exports folder (`exports_dir`: `<account>_holdings.toml`, `wash_radar_*.json`) and
  `reports/<account>_holdings.toml`, which `tjs sanity` and the next run read back; and the
  reports' file names;
- for a plugin, the names `src/taxjson/pipeline/plugin_api.py` exports.

Not kept:

- report text: the console's and the `.sum` and `.rpt` reports', which are for people and
  may change in any release; a change that moves a figure or asks something of you is listed
  here ([output-style.md](output-style.md#what-a-release-keeps));
- `work/`, the gains files included: internal, and rebuilt by every run;
- the Python import paths inside taxjson, which are internal (the old paths still kept for
  now go after the release);
- the FX-on-cash report: `tjs fx-cash`, the `fx_cash_*` keys, the `.tt` cash lines
  (`FXCONV`, `CASHMOVE`, `CASHOPEN`, `CASHBAL`, `CASHBOOK`) and a lock's `fx_cash_v2` part,
  under both ledgers ([limits.md](limits.md#fx-on-foreign-cash-ledger-v2-limits)).

#### First

**Python 3.12 or newer is required (was 3.10).** This affects an install on Python 3.10 or
3.11, such as the system Python of Ubuntu 22.04 (3.10) or Debian 12 (3.11). There the
installer stops with "Python 3.12 or newer is required" before it changes anything, so the
install stays on its release and keeps working. To upgrade, install Python 3.12 or newer
(macOS: `brew install python`; Ubuntu 24.04 and Debian 13 ship one), put it first on `PATH`
and re-run the installer: it makes its environment (`~/.local/share/taxjson/venv`) again
with the new Python. A developer checkout whose `venv/` an older Python made: remove `venv/`
and re-run `scripts/dev-setup.sh`. Why: Python 3.10 reached end of life in October 2026, and
the fixes to the vulnerabilities reported against the dependency locks (soupsieve) do not
install on Python before 3.11.5.

**Then `tjs run` in every year folder you work in.** Each full run now records which
taxjson built the books, and the parse records the cash events beside them
(`work/<account>_<broker>.cash`). Books another taxjson built, or with no record, are refused:
until a full run of this release, `tjs close-year`, `tjs check-filed`, `tjs form-export`, `tjs
t1135`, `tjs sum`, `tjs estimate` (and `tjs amt` and `tjs instalments` with it), `tjs cash` and
`tjs fx-cash --ledger v2` stop (exit 1) with "the books in work/ were built by another
taxjson" and "Run `tjs run` first." (New stops, below). That first run writes a new record of
what each work/ file was built from (a new format; one an older taxjson wrote vouches for
nothing), and the files it kept beside them go (`work/.wash_inputs.json`, now in each wash
file's record; `.missing_history_applied`, `.project_maps_applied` and the `.deps/*.bump`
files, now declared inputs); the books no longer carry a merge time (`merged_at`,
`mapped_at`).

**Then `tjs check-filed` in each year you filed.** It (or the year's `tjs run`) names each
filed figure this release moves (`filed <year> DRIFTED`); the parts below say which books move
and why. It compares in whole cents, so a cent the new rounding moves (Cents, below) is not
drift; `tjs compare filed` lists it. Whether a moved figure means amending that return is for
the CRA's or the IRS's guidance and a tax professional.

**Going back to v0.41.0.** Pin it ([How to upgrade](#how-to-upgrade): `--channel v0.41.0`).
A lock 1.0.0 wrote only adds keys to the format (its `schema_version` stays 2), so v0.41.0
reads it. v0.41.0 refuses a `[carryover] carried_back` key by name: remove it from
taxjson.toml first.

#### New stops

**The filing and cash commands refuse books older than the inputs.** `tjs close-year`, `tjs
check-filed`, `tjs form-export`, `tjs t1135`, `tjs sum` and `tjs estimate` stop (exit 1; t1135,
sum and estimate with nothing printed) until a full `tjs run` finishes: after an input changed
since the last full run (an export, a .tt file, taxjson.toml, ticker.map), after a `tjs run
--account` that left the pass across your accounts behind, and on books another taxjson built
or with no record (First, above). `tjs amt` and `tjs instalments` build on the estimate and
stop with it ("could not compute the estimate it builds on"). `close-year --force` no longer
locks such books (it still passes the other problems it names). Before, check-filed and
form-export warned, and t1135, sum and estimate printed the books' banner ("these books are not
the clean result of the current inputs") and their figures, t1135 with its cash rows left out
and sum with the line-15300 estimate omitted. A script that read their figures after a scoped
run runs `tjs run` first.

In a US project, a lock in `filed/` removed, replaced or put back since the last full run is a
change too (the gains read the locks); one `tjs close-year` wrote since from the books as they
are, of the year the command reads or a later one, is not, so close-year then check-filed, and
a re-close, work as before. close-year now records the hashes of the books it locks: a lock an
older release closed, put in place after the last run, needs a `tjs run` first.

A `tjs run` that is not a finished full run leaves the books refused. Every `tjs run` sets
`work/.inputs_fingerprint.json` (the last full run's record of what the books were built from)
aside before it writes into work/, and only a full run that finishes writes a record again. So
after a `tjs run --account <name>`, a run `--strict` or a pending election stopped
(`--no-input`, exit 3), or a run that failed, these commands, `tjs cash` and `tjs fx-cash
--ledger v2` stop (exit 1) with "no full `tjs run` recorded what the books in work/ were built
from (work/.inputs_fingerprint.json)" until a full `tjs run` finishes, and the checklist's
run-clean step says "the last `tjs run` did not finish a full run". Before, such a run rewrote
the books and the cash events and left the earlier full run's record: with the inputs put back
as it named them, these commands read what that run had built.

`tjs cash`, `tjs fx-cash --ledger v2` and `tjs t1135`'s cash read the last run's parse. The cash
events (deposits, withdrawals, conversions, interest in a foreign currency) were read from the
exports by each command; the parse now records them beside the books
(`work/<account>_<broker>.cash`), and these commands read that record, as every other command
reads the books. An input changed since the last full run stops them the way close-year is
stopped: "the books in work/ are older than the inputs (changed: ...)"; and a run's parse with
no record of an export group's cash events, "no cash events recorded for the <broker> exports
of taxable account '<account>' (work/<account>_<broker>.cash) — run `tjs run` first". `tjs
t1135` (its cash held outside Canada) and `tjs sum` (line 15300 with the ledger v2) refuse then
too; the checklist's fx-cash step says the ledger v2 line is left out and why. The cost: a full
`tjs run` after every input change before these commands (they used to read the exports as they
were), and a run's parse reads each taxable export's cash events once more (one `.cash` file per
account and broker in work/). There is no switch to read the exports anyway: a ledger from
exports newer than the books could disagree with them
([troubleshooting](troubleshooting.md#inputs-changed-since-the-last-full-run-an-older-release-the-books-in-work-are-older-than-the-inputs-from-tjs-cash-or-fx-cash-no-cash-events-recorded-from-tjs-t1135-or-tjs-sum)).

**`tjs close-year` is all or nothing.** Its three writes (the inputs frozen into the year's
own `inputs/`, taxjson.toml rewritten to read them; the reports as filed in
`filed/<year>/reports/`; the lock `filed/<year>.json`) are one step, the lock written last. A
close that stops before the lock puts the first two back, all of it even when Ctrl-C is pressed
again meanwhile, and says "Nothing was written": a file it cannot read or write keeps its one
line and exit 2, with "Nothing was written" under it; any other error (a bug) is one `Error:`
saying so, then its traceback, as before. One that stops after it says "<year> is closed:
filed/<year>.json is written, but the report of the close stopped" first. **What it asks of
you:** reports close-year cannot copy (one it cannot read, a `filed/<year>/` it cannot write)
now stop the close, exit 2, with "the reports as filed cannot be kept: …": fix the file or
folder it names, then close again. It was a warning after the lock, and the year closed with
nothing for `tjs compare filed` to diff against. A year an older release left half filed (the
lock, the frozen inputs, no `filed/<year>/reports/`): `tjs close-year --force` in its project
keeps the reports and writes the lock again with the same totals. No figure moves.

**A loss carry-back the ledger can't tell now stops the close (Canada).** In year folders
`tjs carryover` reads the lock your prior year's lock opened from, and each one behind it: a
year closed in its own folder is that record, and a T1A carry-back its return made stays made.
A later year's `carried_back` and carry-forward can move where that year was rebuilt from the
books: compare the later lock with `tjs carryover`, and re-close it only if it differs. A year
with no lock (taxjson started after it, or its lock is gone) is still rebuilt, and its row
meets a `[carryover] claimed` amount from its loss, though its return may have carried back
nothing. Where the project year's carry-back depends on that and no lock settles it,
`tjs carryover` prints the carryforward as "can't tell", `tjs estimate` prints the
carry-forward as unknown and `tjs close-year` stops, naming the year; before, the close went
through on one reading. You are asked only when the year has a loss left to split and its
carry-back depends on the answer. In v1.0.0 to v1.1.0 a balance you typed in
`[estimate] other_losses` was read as a floor (60 carried in after a loss of 100: at least 40
carried back), and where that was all the claim allowed nothing was asked; from the release
after v1.1.0 the balance settles nothing and you are asked wherever this year's carry-back
depends on the answer (see "A typed balance no longer answers what an earlier year carried
back", above). Answer it in taxjson.toml with `[carryover] carried_back = { 2022 = 0 }` (what
that year's T1A carried back, 0 for none), or put that year's close-year lock in the project's
`filed/`, then run the command again. The message gives the exact line for each reading (from
the release after v1.1.0, by the year the loss went back to where that matters:
`carried_back = { 2022 = { 2021 = 40.00 } }`). An entry carried into the next year's
taxjson.toml, once a lock records the answer or nothing rests on it, is an `Info:` note saying
it can be removed, never a stop; one that contradicts a lock or the books, or exceeds the
claims that year could meet, is refused.

**A stale lock behind the year now stops the close (Canada).** When an earlier year was closed
again (`tjs close-year --force`) after the year between, that year's lock still opens with the
old balance. `tjs estimate` then prints the carry-forward as unknown and `tjs close-year`
stops, naming the year to close again first (`tjs close-year --force` in its project); before,
only `tjs carryover` warned and the close went through on the old balance.

**A close stops when the carryover ledger fails, or left a taxable account's book out
(Canada).** For a year with a T1A carry-back in `[carryover] claimed`, a close now stops;
before, it locked the whole loss as carried forward. Only if that was the state when you
closed: compare `carryforwards` in `filed/YYYY.json` with `tjs carryover` (TJ-1422, TJ-1426,
TJ-1429). What a script reads in that state: Scripts and `--json`, below.

**Broker rows that were booked as they stood now stop the run.** A parser booked these rows
with no check. Each refusal names the export, its line and the fix: correct the row from the
broker's statement, or delete it and enter the trade as a `.tt` line, then `tjs run`. A run
that passes gives the figures it gave, but for the fixes under the figures that move, below.

- Webull: a BUY whose Quantity is negative with no cash (it was booked as a buy of the
  magnitude); a share trade at Price 0 carrying Proceeds (booked at price 0, its Proceeds
  unchecked); two $0 rows of one option contract at one moment before its expiry, nothing
  held (each counted the other as held, so both were booked as closes).
- Coinbase: a Buy whose Quantity Transacted is negative with a blank Total (booked as a
  purchase of the magnitude).
- Questrade: a Buy or Sell of shares at Price 0 carrying a Gross (booked at price 0, its
  Gross unchecked; an assignment's stock leg at Price 0 is booked at its cash, as before); a CAD-settled trade (`EXCHANGE RATE` in the Description) whose Net Amount is
  0.00 (booked at a cost of Gross x rate) or whose rate is 0 (booked on the CAD listing at
  the USD price): fix the Net Amount and the rate from the trade confirmation; a Symbol of
  `.TO` alone, or a BRW journal row with a blank Symbol whose pair's other leg names no
  security either (fill in the security's symbol); a
  stock-split row carrying cash (the cash was dropped): make it a split row at Net Amount
  0.00 and a cash row of what the cash is, such as a DIV row.
- Interactive Brokers: a Corporate Actions split whose Proceeds is not 0 (the cash was
  dropped): set the Proceeds to 0 and write the cash as a `.tt` line of its own, the sale of
  the fraction (cash in lieu) or a DIVIDEND, as the message spells out (a charge, Proceeds
  below 0, as what the statement says it paid for); a share leg coded A (an assignment) at
  T. Price 0 and Proceeds 0 (booked at $0 cost): fill them
  from the statement; a section whose header row names no columns (its rows were read as
  blank): download the statement again. A cash takeover whose Proceeds is 0 is still booked
  at the description's rate, now with a warning naming the amount to check. A dividend
  distribution IB's accrual cannot settle: one with shares lent too (a payment in lieu beside
  the rows) that the accrual does not explain, an accrual with no Quantity, or `Po` rows of
  different rates that the cash bears out neither added nor as the last: write each row's
  rate into its Description as IB prints it (`USD 0.10 per Share`) (TJ-2598).
- RBC Direct and Interactive Brokers: a warrant whose root names none of the day's share
  listings (a SPAC's warrant into the new company) pairs only when it is the day's one
  exercise; exercised beside other warrants, it is now refused (RBC) or said with an
  ATTENTION line (IB), where it took the share leg the others left: book it in a `.tt` file
  as the message says (TJ-2547).
- Generic CSV: a futures row that no reading of its amount fits, neither a cost nor a credit
  matching the price's sign with its fee (it was booked at the price-sign reading, a
  notional of the other sign): check the amount, the fee and the price's sign against the
  statement. A trade at a stated price of 0.00 carrying cash is still booked at its amount,
  now with one warning per file naming the count and the first row: blank the price cells
  if the export has no prices. A futures fill at a stated price of 0 (its only cash is its
  commission or a rebate) whose amount is not its fee, with a fee column; with none, any such
  fill in a file of unsigned amounts, a buy too, though its amount was booked as its cost:
  nothing there tells a charge from a rebate. Export the amounts signed, map the fee column,
  or enter the fill as a `.tt` line.

**Typed `.tt` cash and settlement values.** A `.tt` line whose `cash=` amount is no number
(`1.2.3`) is refused now, naming the line: fx-cash skipped that cash. A settled futures line
whose `settle=` value has an empty field (`LO,,100,5,USD`, a comma first or last), a NaN or an
infinity, or a rate of 0 or below is refused too: its fields were read shifted. Write each
amount and field out and
`tjs run` ([troubleshooting](troubleshooting.md#a-tt-line-is-refused-cash-the-cash-the-event-paid-)).
`taxjson-convert-tt` writes none of these. Cash paid after its row's date keeps every digit of
an amount typed past 10 digits, so fx-cash's ledger can move by a cent there.

**A generic mapping finds a header below a title.** A mapping's columns, and a
`[signature]`'s names, are looked for in a file's first 20 rows, not its first line only:
an export with a title, an account line or a blank line above its header is read. If a
`[signature]` of yours (a folder's `generic.toml` or a layout) names the columns of a
supported broker whose export has lines above its header (Webull, Coinbase), that export is
now refused as ambiguous, as one with its header on the first line always was: narrow the
signature, or give the file a sidecar. `tjs redact` now blanks the lines above a generic
export's header.

**Generic exports of several broker accounts are said.** A generic mapping's `account`
column (or its `[broker] account`) naming more than one broker account, in one file or across
an account's files, is now an ATTENTION line: every row is booked to the one taxjson account.
Split the exports into one folder per account, or set `combined_broker_accounts = true` on a
taxable account if one account is meant. Refused now: exports where one account is a
registered plan (a mapped `account_type` of TFSA, RRSP...) in a taxable taxjson account, and
a sheltered account with `combined_broker_accounts = true` whose accounts the `account_type`
column does not name as one plan (map the column, or split the folder). A run that completes
gives the figures it gave.

**Two spellings of one symbol that differ only in letter case stop `tjs run`; one spelling,
in any case, is the upper-case symbol.** Every corporate-action reader now reads a symbol upper
case as the parsers do (the corporate actions kept the export's case: an Interactive Brokers
spin-off of `PARNt` into `SPNCo` was booked under those spellings), and so does a holdings
file `tjs sanity` compares; a broker export's symbol cell is read upper case for every broker
(RBC, Interactive Brokers, Webull and Questrade's fee rows kept the cell's case). Two
spellings (`zyab` and `ZYAB`, in one file, two files or two
accounts, a trade and a corporate action) stop the run with "Error: the exports spell
ZYAB.TO 2 ways, differing only in letter case", until ticker.map says which they are:
`GLOBAL zyab.TO ZYAB.TO` (one security) or, for a lower-case class letter, `DISTINCT
ZYXa.TO ZYXA.TO` (two: booked `ZYX.A.TO`). Such a line, whose symbols differ only in case,
was a no-op note before. One that cannot be kept apart, its lower-case spelling no class
letter (`DISTINCT zyxa.US ZYXA.US`, a no-op note before), is now a ticker.map problem that
stops the run: delete it, or write `GLOBAL zyxa.US ZYXA.US` if the exports spell one
security so. **Who is affected:** a project whose exports have a symbol cell
with a lower-case letter: no broker is known to write one, so an export edited by hand.
**What moves on a re-run:** one spelling, any case: the symbol's name (`zyab.TO` is
`ZYAB.TO`), and the ticker.map lines naming `ZYAB.TO` now reach it. Two spellings, once the
`GLOBAL` line is written: the two pools RBC, Interactive Brokers and Webull kept become one,
so a loss sold in one spelling and bought back in the other within 30 days is denied (an
RBC account that sold `zyab` at a loss of 20 and bought `ZYAB` back: denied 0 before, 20
after; Canada, `CA-SL-01`, a wash sale in the US). A corporate action's event id is
unchanged for exports spelled in upper case. Where it hashes a symbol written in place of an
ISIN (RBC; an Interactive Brokers parent with none), that symbol is spelled as the books
spell it, so an event read from a lower-case cell takes the id of its upper-case spelling,
and overlapping exports in two spellings are one event with one election; an election in
`manifest.json` saved under the old id is carried over to the new one, with a note in the
account's summary ("note: election ... carried over to ...")
([troubleshooting](troubleshooting.md#error-the-exports-spell-zyxato-2-ways-differing-only-in-letter-case-zyxato-in-inputsmarginrbccsv-zyxato-in-inputsmarginrbccsv)).

**A sale at an unknown cost fails the missing-history step.** A sale of units an `OPENING ...
cost=unknown` line opens is out of the totals, to report by hand (CA-ACB-11); `tjs run` now ends
with a `Warning:` naming it (symbol, date, account), and `tjs checklist` fails missing-history on
it (exit 1) where it passed before. Give the OPENING line the cost (`OPENING <date> <SYMBOL> <qty>
<CUR> <total-cost>`) or write the position from a positions report with `tjs opening`, then
`tjs run`; or, to keep reporting the sale by hand, `tjs checklist --done missing-history` (the
mark answers the sales it saw; a new one asks again). No figure moves; `tjs compare filed` lists
`run_summary.json` as changed on a year closed before the upgrade, for its new
`unknown_cost_sales` key
([troubleshooting](troubleshooting.md#tjs-run-ends-with-warning-not-in-the-totals-1-sale-at-an-unknown-cost-qzqto-2025-06-02-in-margin--add-the-cost-to-its-opening-line-and-tjs-checklist-fails-missing-history-on-a-sale-an-opening--costunknown-line-covers-an-older-release-said-nothing-and-the-step-passed)).

**A sale at an unknown cost also stops a close that splits a T1A carry-back (Canada).** For a
sale with an unknown cost (`OPENING ... cost=unknown`) after the last locked year, up to the
project year, in a year with a loss or a carry-back and a T1A carry-back claim in `[carryover]
claimed` (TJ-1436), `tjs close-year` now stops, naming the sales: the split rests on a ledger
that leaves them out. Give them a cost, or pass `--force` (or answer yes on a terminal) to lock
the split as computed. The lock then records `carry_back_incomplete`, which next year's `tjs
handoff` reports until you re-close. `tjs estimate` keeps its figures, marks them and warns,
the reason now on its own line; its `--json` adds `carry_back_incomplete`. `tjs checklist`'s
carryover step asks for attention, so a plain `close-year` lists it. With no claim nothing
stops. A lock written before this: it may be off by the claim; compare `carryforwards` in
`filed/YYYY.json` once the sale's result is known.

**`tjs t1135` gives no verdict while a holding's ISIN and listing could reverse it, or while a
holding's cost is unknown (Canada).** If your books hold a symbol that `tjs t1135` already
warned about ("N symbol(s) on a Canadian listing carry a foreign ISIN", or "... on a foreign
listing carry a Canadian ISIN"), and counting it the other way would move the total across
the threshold, the verdict line no longer says "no T1135 required" or "FILING REQUIRED": it
reads `=> NOT RESOLVED: below (or over) the ... threshold as counted, but SYMBOL may (not) be
foreign property ...` and gives the two `T1135` lines that settle it, and the checklist's
t1135 step needs attention until then. No cost figure moves. **What to do:** add the line
that applies for each symbol named to ticker.map, as the report names it (after a ticker
change, the line on the holding's first symbol, which covers the whole year), then
`tjs run` and `tjs t1135`. Which line applies is a question about the issuer's residence,
for the CRA's T1135 guidance or a tax professional. Where counting it the other way cannot
change the result, the verdict stays, with a line under it: "Counting SYMBOL the other way
(ISIN and listing disagree) does not change this"
([troubleshooting](troubleshooting.md#tjs-t1135--not-resolved-below-the--threshold-as-counted-but-fgnto-may-be-foreign-property-a-foreign-isin-on-a-canadian-listing-with-it-the-maximum-is--or-over--as-counted-but-qzwus-may-not-be-foreign-property-tjs-checklist-the-t1135-test-is-not-resolved)).

Below the threshold with a foreign property at an unknown ACB (an `OPENING ... cost=unknown`
line: shares bought before your files begin), the verdict read "no T1135 required" beside a
`! SYMBOL: unknown ACB, cost understated` line; it now reads `=> NOT SETTLED: below the ...
threshold, but the cost of SYMBOL is unknown — add its purchase ...`, and the checklist's
t1135 step needs attention. **What to do:** add the purchase (an older export, or an OPENING
line with its cost; `tjs find-missing-history` names them), then `tjs run` and `tjs t1135`
([troubleshooting](troubleshooting.md#tjs-t1135--not-settled-below--cad-but-the-cost-of-fgnto-is-unknown--tjs-find-missing-history-older-releases-below-the--threshold-but-the-cost-of-fgnto-is-unknown-or-no-t1135-required-beside--fgnto-unknown-acb-cost-understated)).

Where a filing is required but the part is not decided (the year still open, or a cost
unknown, with the maximum under the detailed threshold; or a holding counted the other way
would take it across), the verdict line reads "Part A or Part B open (...)" with the reason,
where it read "simplified method (Part A)": the `tjs init --demo` project's reads "Part A or
Part B open (some cash's cost is unknown)". Nothing to do.

A foreign listing whose dividend or return-of-capital rows carry another foreign country's
ISIN (an Irish issuer's shares on a US exchange) is named in a new warning, `1 symbol(s)
counted under one foreign country carry another's ISIN: FGN.US (IRL, counted under USA)`,
and a `! ` line, and listed in `--json` `review_symbols`. No figure or verdict moves. **What
to do:** check the issuer's country and add `T1135 SYMBOL COUNTRY` to ticker.map: the
issuer's country, or the one it is counted under to keep the row where it is (either line
ends the warning; `tjs t1135 --details` names both), then `tjs run` and `tjs t1135`
([troubleshooting](troubleshooting.md#tjs-t1135-warning-1-symbols-counted-under-one-foreign-country-carry-anothers-isin-fgnus-irl-counted-under-usa-and--1-symbols-with-another-countrys-isin-than-counted-fgnus-irl)).

**`tjs run --fast` is gone: every `tjs run` rebuilds everything.** A script that passes
`--fast` now stops with `Error: unrecognized arguments: --fast` (exit 2): drop the flag.

#### Canadian figures that move

**Canada: a listing journal that left a millionth of a share or less.** A broker's journal
between two listings of one security (and, in one account's own figures, a move to another of
your accounts) that left a rest of a millionth of a share or less cleared it whatever it cost;
its cost was stranded ("pool is EMPTY but carries ... of stranded basis") and the sale of the
rest booked no gain. The rest is now held when it costs half a cent or more, and its sale is
realized. A filed figure moves only for such a rest that was then sold: a re-run of that year
books the gain or loss its sale left out. To check a year: `tjs run` said the warning only
while the rest was unsold; once it was sold there was no warning, and `tjs list` showed a tiny
negative position of the symbol (under a millionth of a share, a short nobody opened) after
the journal or the move. With neither, nothing to do.

**Canada: a holding a rename or a listing journal merged shows the later of the two
purchases.** When a ticker change brought shares into a ticker you already held or had bought
and sold (a `.tt` RENAME, a broker's rename row, a SPLIT naming a new symbol), the merged
holding kept the EARLIER of the two holdings' last purchases, and of their opening lots'
dates (onto a ticker sold out, the shares brought in kept their own dates whole); it now
keeps the later, as one holding bought twice does (CA-ACB-RENAME, CA-OPEN-01). The same for
a journal between two listings, in the native-currency books (holdings, `tjs sanity`;
CA-XLIST-01). A re-run moves, for a sale of such a holding, its days held (fewer) and
Schedule 3's year of acquisition (`tjs form-export`: later), and the date `tjs harvest`'s
TX_ADD and the planning views' 30-day window count from: a holding bought into less than 30
days ago, or renamed onto a ticker bought less than 30 days ago and sold, no longer reads as
clear. No gain, cost or denial moves, and nothing moves for a rename onto a ticker you never
held: the source's dates carry, as before. To check a year: `tjs renames` lists each ticker
change; one into a ticker you also held, or had bought, before its date is such a merge.
With none, and no journal between two listings, nothing to do.

**Canada: a denied loss waiting for a position that a journal or a move in opened.** A
superficial loss denied with no purchase left to carry it waits for the position the symbol
next opens. When that position was opened by a listing journal from another listing of the
security, or (in one account's own figures) by a move in from another of your accounts, the
waiting amount was never added: the later sale's cost lacked it, although its record said the
denied loss was recovered. It is now added, as for a purchase. A filed figure moves only for
such a sale: a re-run of that year lowers its gain (or raises its loss) by the denied amount.
To check a year: a denial in `tjs run`'s list whose replacement was sold again within the 30
days, followed by a journal or a move in of that symbol while none was held. With no such
sequence, nothing to do.

**Canada: a denied loss waiting while a journal or a move out left the symbol short.** A
superficial loss's addition that waits on the symbol's pool now joins only a long position: a
short is not the shares held at day 30 (CA-SL-07, CA-SL-19). When, while the amount waited on a
flat pool, a listing journal or a move of your own took out units the books never bought (the
pool short by them, at an unknown cost), the row that later covered that short and opened the
long position lost the denied amount: v0.41.0 added it to no position. It is now added to the
long position that row opens, so a re-run lowers the gain (or raises the loss) of that
position's later sale by the denied amount; the covering row keeps its own gain or loss. To
check a year: a denial in `tjs run`'s list whose replacement was sold again within the 30 days,
then a journal or a move out of that symbol while none was held. With no such sequence, nothing
to do. A denied loss still waiting when the books end is now said: `Warning: OLD.TO: a denied
superficial loss of 1000.00 still waits for a long position at the end of the books: no ACB
holds it`
([troubleshooting](troubleshooting.md#canada-warning-oldto-a-denied-superficial-loss-of-100000-still-waits-for-a-long-position-at-the-end-of-the-books-no-acb-holds-it)).

**Shares of a rename's target bought before the rename no longer deny a loss on the old
ticker (Canada).** When a ticker change or merger brought OLD into NEW, NEW's own shares
bought before the rename counted as identical property to OLD, so a NEW purchase in the
window of an OLD loss denied it, and the loss came back on those shares' sale. The rule is
now (CA-ACB-RENAME): NEW's own trades dated more than a week before the rename are another
security (a buyer would prefer one over the other before the merger),
while a NEW trade within that week (a broker booking the new ticker early), and every trade
after the rename, is the same security as OLD. The other way round, a loss on NEW's own
shares more than a week before the rename is no longer denied by OLD's shares the rename
brings into NEW. Re-run such a book after the upgrade: the loss is allowed in its own year
and the later sale realizes its paid cost alone, so the figures of both years can change;
`tjs wash-sales --explain` shows what the denial pass took as the replacement
([troubleshooting](troubleshooting-history.md#canada-a-loss-on-a-ticker-later-renamed-or-merged-into-another-is-denied-as-superficial-by-shares-of-the-target-bought-before-the-rename)).

**Canada: each account's written options are its own position.** An option series had one
pool across your taxable accounts, so a contract bought in one account closed the same series
written in another, and a write sold a contract another account held. The written contracts
are the writing account's own obligation now (`CA-OPT-12`): only its buy-back, assignment or
expiry closes them, at its own premium (a move of written contracts between two of your
accounts carries them to the receiving account from the first moment of the move's day at
which the sender holds them, the sender read by how the broker signs its transfer rows, and a
move of bought contracts leaves the sender at that moment too; a `Warning` names a move that
reads more than one way); a purchase in another account is a contract
bought, pooled with the other accounts' bought contracts; a sale past the account's own bought
contracts writes, and a row that does both is two parts. For a book that buys a series in one
account and writes it in another the figures move: the buy-back booked in the buying account
is gone, each account's contracts stay open until it closes them, the bought contracts count
as held at day 30 for the superficial-loss rule (a loss they back is denied, its amount added
to their ACB), and `tjs list` shows each account's position. An assignment on more contracts
than the account wrote (an expiry row past them, or an exercise past the contracts it bought,
alike) closes only its own and opens nothing: the other account's contracts stay open for its
own close, the assigned shares carry this account's premium alone, and a loss the contracts
bought at 0 denied is allowed, with a `Warning` (the files hold more assignments than writes). A move between your accounts that no reading fits
is booked as bought contracts leaving the account whose row is negative in every convention
(Questrade's rows gave a written one), and a move reads the sender's trades dated before it
first, whatever their settlement: the figures of such books move too. Re-run `tjs run`; on a closed
year `tjs check-filed` can show the change as drift
([troubleshooting](troubleshooting-history.md#canada-an-option-bought-in-one-account-closes-the-same-series-written-in-another-a-write-in-one-account-sells-the-contract-another-account-holds)).

**A denied loss beside a marked short of the same stock (Canada).** When a loss was denied
as superficial, its replacement was a holding the symbol had not opened yet when the denial
was placed (shares of the ticker a later rename or merger brings the loss symbol into, bought
in the window), and a short the broker marks (RBC "SHORT.", an IB sale coded O) of that
symbol was open at the time, in any of your accounts, the denied amount lowered the short's
proceeds instead of waiting for the replacement: the replacement's sale showed its gain at
the paid cost alone and the cover showed the denied loss in its year. Re-run such a book
after the upgrade: the denied amount is in the replacement's ACB and comes back when it is
sold, and the cover's gain or loss is the short's own, so the figures of both years can
change. A book with no marked short, or whose replacement's pool was open when the loss was
denied, is unchanged
([troubleshooting](troubleshooting-history.md#canada-a-loss-denied-as-superficial-comes-back-in-the-year-a-marked-short-of-the-same-stock-was-covered-not-when-the-replacement-shares-were-sold)).

**A cost adjustment entered beside another account's marked short (Canada).** When an
ADJUST (a `.tt` line, a stock dividend's declared amount, a fund's `[[distributions]]` entry)
in an account that holds no short of the symbol was dated while a short of that symbol the
broker marks (RBC "SHORT.", an IB sale coded O) in another account was the symbol's only
open position, it was booked as that short's compensation payment: the cover's gain changed
by the amount and the shares the ADJUST was for were sold at their paid cost alone. Re-run
such a book after the upgrade: the ADJUST stays on the symbol's pool (the run warns that it
hits an empty pool, as for any adjustment dated when no shares are held: re-date it onto the
shares it belongs to if that is not what you meant) and the cover's gain or loss is the
short's own, so both figures change. An ADJUST in the account that holds the short is
unchanged
([troubleshooting](troubleshooting-history.md#canada-a-cost-adjustment-entered-in-one-account-is-booked-as-a-short-sellers-compensation-payment-on-a-marked-short-in-another-account)).

**A denied loss whose rebuy was sold again inside the window (Canada).** When a loss was
denied as superficial, the first purchase after the sale (shares, or a call on them) was sold
again before day 30, and the position held at day 30 came later in the window (bought, or
brought in by a rename or merger), the denied amount was added to the rebuy's ACB and came back
on its sale, which was listed as a second superficial loss and denied again, and so on down the
window. Re-run such a book after the upgrade: the sold-out rebuy is no replacement; the denied
amount is in the ACB of the purchases held at day 30, each up to what it opened in the order
of CA-SL-10, and comes back when they are sold (`tjs wash-sales` names them; when no purchase
opened the held position, the shares coming by a rename or merger, the addition waits from the
sell-out for them). When a registered or affiliated account bought in the window before the
taxable purchase held at day 30, that purchase now comes first in the order and the denial is
lost for good where it was deferred onto the taxable shares. When the position held at day 30
was opened by an opening balance (missing history) after the sell-out, the denied amount now
joins that position's cost and comes back when it is sold, where it was lost before (the
later sale then realized the whole proceeds against a cost of nil); the rebuy's sale shows
its own gain or loss, or its own smaller loss, and the total denied falls by the chained amounts
while the ACB of the shares held is the same. The two years' total is unchanged; a gain can move
from one year to the other (a round trip inside the window that showed 0 now shows its gain, and
the later sale a larger loss). A book whose rebuy was held through day 30 is unchanged
([troubleshooting](troubleshooting-history.md#canada-a-loss-denied-as-superficial-comes-back-on-the-rebuy-sold-again-inside-the-window-which-is-listed-as-a-second-superficial-loss-instead-of-on-the-shares-held-at-day-30)).

**A sale filled in parts, replaced in a taxable and a registered account (Canada).** When one
sale was filled at different prices (one account, one day) and its replacement shares were held
at day 30 partly in a taxable account and partly in a registered one (or by an affiliated
person), the part of the loss deferred into the taxable replacement's ACB and the part lost for
good depended on which fill the export listed first. Re-run such a book after the upgrade: the
sale's denied units are drawn on its replacements once, in acquisition order against the sale's
last fill (a purchase between two fills counts as before the sale), each holder up to the units
it holds at day 30, and each fill takes its units' share, in either order, so the replacement's
ACB and the amount lost for good can both change; the sale's moment in that order is its last
losing fill. A sale with one fill is unchanged; one in fills with two replacements and a sale
between them moves a little in taxable accounts too (each fill takes its units' share of both
replacements), across a year end when the replacements straddle it
([troubleshooting](troubleshooting-history.md#canada-a-sale-in-two-fills-replaced-in-a-taxable-account-and-a-registered-one-defers-more-or-less-of-its-loss-depending-on-which-fill-the-export-lists-first)).

**Two puts assigned at one moment, delivered in two rows (Canada).** When two put assignments
at one moment delivered their shares in two marked rows with a sale between them, or in two rows
of unequal size, one put's premium could lower the cost of the shares the other put delivered,
and a delivery could carry no premium at all. Re-run such a book after the upgrade: each premium
lowers the cost of its own assignment's shares, so the sale between the deliveries and the ACB
of the shares held change (their total does not). A single assignment's delivery is unchanged
([troubleshooting](troubleshooting-history.md#canada-two-puts-assigned-at-one-moment-deliver-their-shares-in-two-rows-and-the-premium-of-one-put-lowers-the-cost-of-the-shares-the-other-delivered-a-delivery-row-with-no-premium-at-all)).
In the same book, a delivery row that is the delivered quantity of neither put (two rows of
150 for a 2-contract and a 1-contract put), or of both (two 1-contract puts delivered as two
100-share rows), belonged to the put whose row was nearer: it is now theirs pro rata by
contracts (each 150 is 100 of the one and 50 of the other; each 100 is half each), in whole
shares, so the figures are the same in whatever order the export lists that day's option rows
and marked delivery rows. Every other assignment (a put at another strike, an exercised call)
pairs as before; the tied puts then share what the deliveries have left, a delivery at the
strike first, then a marked one, then one of exactly a put's quantity, the nearest day first.
Re-run such a book: the sale between the deliveries and the ACB held move, their total
does not. Where several rows are exactly one of the puts' quantity (two 100-share rows and a
200-share row for a 1-contract and a 2-contract put), the first in that order is that put's;
it was the row nearest its option row, so a sale between the rows moves by the premiums'
difference when the export listed another row nearer. Unchanged: puts at different strikes,
an exercise beside an assignment, a plain purchase at the strike listed before its option row,
and a US project
([troubleshooting](troubleshooting-history.md#canada-two-same-strike-puts-assigned-at-one-moment-share-a-delivery-and-the-sale-between-the-deliveries-or-the-acb-held-changes-when-the-two-option-rows-are-listed-the-other-way-round)).

**An assigned option's row was walked twice (Canada).** When an option's stock leg is dated
before the option's ASSIGN row and that leg's loss was a superficial loss, the solver's later
passes walked the option row twice: the inventory showed the option still open, and the
gains could be off by the phantom close. Re-run such a book after the upgrade: the inventory
is flat, and the figures of that year can change. Other books are unchanged
([troubleshooting](troubleshooting-history.md#the-inventory-shows-an-assigned-option-still-open-quantity-1-or--1-when-its-stock-legs-loss-was-a-superficial-loss)).

- A Canadian loss where one of your accounts (taxable, registered or affiliated) holds a call
  on the shares as an opening balance (an `OPENING` line) dated the day of a split on the
  underlying (TJ-1957): the quantity denied and `total_disallowed` can move by the split
  ratio. The opening balance is read in the day's opening units, as a share row was. Re-run;
  if that year is closed, compare its lock with the new figure.

##### Carry-forwards and T1A carry-backs (Canada)

These move `tjs carryover`'s rows, `tjs estimate`'s figures or a new close's split in the
books each names; a lock already written changes only if you close that year again.

- `tjs carryover` on a closed year with a carried-in balance and a `[carryover] claimed` line under
  an earlier year (TJ-1495, TJ-1547). The row's `carried_back` and `claimed_applied` can move to the
  lock's figures, and `carried_back_to` with them; a script reading `--json` may see `unmatched_claims`,
  `claims_waiting` and `claims_beyond` where it saw none. The lock was right, and that year's return
  doesn't change.
- A year after a closed one with its own `[carryover] claimed` entry, inside the window of a claim
  (TJ-1547, TJ-1558, TJ-1565): `tjs estimate`'s `losses_carried_back`, `tjs carryover`'s rows and a new
  close's split can move. An entry is met by what its lock applied, and only a later year's loss can
  meet the rest. Holding every earlier lock in `filed/`, a loss carried back too much, so a lock's
  carry-forward was too low. With an entry above what the lock applied, the rest could be lost, so it was
  too high. If you closed such a year, compare its lock with `tjs carryover`, and re-close only if it
  differs.
- Year folders, with a T1A claim the prior year's lock didn't use up and a later year's loss inside its
  window (TJ-1554): `tjs estimate`'s `losses_carried_back`, `tjs carryover`'s rows and a new close's
  split can move, with or without a year's own entry. The carry-forward falls, and the row before the
  prior lock now shows no carry-back the lock doesn't support. If you closed such a year, compare its
  lock's `carried_back` and `closing` with `tjs carryover`, and re-close only if they differ: what you
  carried forward may also be on your T1A. Where the figure rests on what an earlier return carried
  back, the close stops (the carry-back "can't tell", under New stops).
- A return filed with another tool (`tjs close-year --filed-dispositions`) whose loss is above the
  books', or that the books don't show, with a T1A carry-back claim in `[carryover] claimed`
  (TJ-1452). The lock kept the claim's rest in its carry-forward. If you closed in that state, re-close
  with `--force`: `carried_back` and `closing` move. Compare them with what you filed. `tjs carryover`
  now folds a closed year on the gain its lock records as filed, so its row for that year can change
  (TJ-1473, TJ-1485). `tjs estimate` stays on the books; when they differ from the lock it adds
  `Locked for YEAR` (`--json`: `locked_split`) (TJ-1489).
- `tjs close-year` (TJ-1413): only if you pressed Ctrl-C during a close that went on
  anyway, for a year with a T1A carry-back in `[carryover] claimed`. That lock may carry
  the carried-back loss forward too: compare `carryforwards` in `filed/YYYY.json` with
  `tjs carryover`.

##### The brokers' rows and ticker.map (either country)

Each moves figures only in the books it names, in a Canadian or a US project.

**Interactive Brokers: an ordinary dividend and a return of capital (or a capital gain) of
one distribution show the shares held, and `tjs div-estimate` moves.** Where not every row
states a per-share rate and IB accrued the payment in its own currency, each row was at its
amount divided by the accrual's whole rate (10.00 and 30.00 of 0.40 a share on 100 shares:
25 and 75 shares at 0.4). A re-run gives each the shares it was paid on and its own rate
(100 at 0.1, 100 at 0.3) in `tjs divs`, and the rows' ids change. No booked amount moves
(income, cost, gains, slips). `tjs div-estimate` reads the share counts, so its figures for
such a security change to the right ones (its last amount per share, and the 12-month
estimate with it). In a statement of two accounts, each
account's rate-less dividend rows now take that account's accrual (the second account's
could show the first one's shares). Where IB accrued a `Po` row for each character, a row
that is the whole payment is at those rows' rates added, where the cash or the rows'
stated rates bear that out (it was at the last row's: 40.00 of 0.10 and 0.30 a share
showed 133.33 shares at 0.3, now 100 at 0.4). A dividend row
posted after the pay date that the accrual does not account for (the next payment of a
weekly payer, its own accrual in no statement) has no share count, where it showed a
wrong one: the row says so (`no_share_count`), `tjs div-estimate` leaves it out of the
per-share figures and says so under the position (it does not borrow the nearest
payment's count for such a row), and `tjs divs` shows 0 in its text listing: download the
statement that holds its accrual. A distribution the accrual cannot settle now stops the
run (New stops, above; TJ-2598; docs/troubleshooting.md).

**Generic CSV: a futures fill at a stated price of 0 books its amount as its commission or
rebate.** Its notional is 0, so its only cash is the commission (or a rebate). The price's
sign was read as the cash's, so a sale's 2.50 commission was booked as 2.50 of proceeds
received: the close's loss was twice the commission too small. A re-run changes those
contracts' gains (each by twice the commission) and the notional shown for that fill (now
0). With a fee column, the fee is the cash; with none, a negative amount is a charge and a
positive one a rebate in a file whose buys show their cost negative. A fill nothing there
tells apart is refused (New stops, above).

**Questrade: a split after an option assignment or exercise, or after a currency journal,
gets its ratio from the right side.** The split's ratio is read against the position, and an
assignment's or exercise's stock leg, or a BRW journal leg, that carried the holding across
zero was not counted: a short of 50 assigned 100 shares, then split 25 on 50 shares, was
booked as `SPLIT` 0.5 (it is 1.5), with no warning, and 50 on 50 was not booked. A re-run
changes that security's share count after the split and the gains on later sales; `tjs
events` shows the new ratio.

**Questrade files written by `tjs fetch`: a trade held twice, the second row with a blank
Symbol.** Until this release a re-fetched activity whose Symbol came back blank was added as
a new row. For an option both rows were booked: twice the contracts, twice the premium and
cash, and in a taxable account twice the gain or loss. **What to do,** once per Questrade
account you fetch: run `tjs fetch` over the years you fetched before (`tjs fetch --year N`
for a past year), then `tjs run`. A fetch that finds such rows names them
(`questrade_<year>.csv: dropped N rows with a blank Symbol ...`) and keeps the file as it was
beside it (`questrade_<year>.csv.bak`); those trades are then booked once, so the account's
positions, its cash and the year's gains move. If you cannot fetch those dates again, `tjs
run` names the pairs' lines in a `Warning:` at its end: check the broker's statement, delete
the blank row when it shows one trade, keep both when it shows two. Then check the account
with `tjs sanity` against the broker's positions. A year you closed from such a file may hold
the doubled trade: `tjs check-filed` lists what moved; what to do about a filed return is a
question for the CRA's or the IRS's guidance and a tax professional. Nothing changes for a
file with no such pair
([troubleshooting](troubleshooting-history.md#tjs-run-questrade-warning-margin-questrade_2025csv-lines-12-and-14-differ-only-by-a-blank-symbol-probably-one-trade-fetched-twice-the-account-shows-twice-the-option-contracts-it-holds)).

**An `EXTRACT` symbol in lower case, or on a Canadian venue other than `.TO`, joins the
broker's pool.** An `EXTRACT` line's symbol (after the second `|`) was kept as typed, so
`EXTRACT old sample holdings | CAD | zyab.TO` booked the rows it matched under `zyab.TO`,
and `... | CAD | ZYAB.V` under `ZYAB.V`: each an ACB pool of its own beside the broker's
`ZYAB.TO`. The symbol is read upper case now, as every other ticker.map symbol always was,
and a Canadian venue is spelled as every parser and `.tt` row spells it: `ROOT.TO` for a
`.V` on a CAD line and for `.CN`, `.NE` and `.VN` on any line, a preferred series dotted
(`ZYPF.PRA.TO` is `ZYPF.PR.A.TO`). A `.V` on a line for another currency or any (`*`) may be
a class letter: `tjs run` refuses it ("Error: 1 ticker.map problem(s)"), naming the line to
write.
**Who is affected:** a project whose ticker.map has such a line: `grep -in '^ *extract'
ticker.map` (the keyword is read in any case) and look at the last field for a lower-case
letter, a `.V`, `.CN`, `.NE` or `.VN` suffix, or an undotted preferred series. **What moves
on a re-run:** the two pools become one, so the holding's ACB per unit is the average of
both; a loss sold from one pool with the shares bought back in the other within 30 days is
now denied (Canada, `CA-SL-01`; in a US project a wash sale), its amount added to the
repurchase's cost, so that year's net gain rises and a later sale's falls. The lines that
name the books' spelling now apply to those rows too: a `GLOBAL` or `TOBASE` rename of
`ZYAB.TO`, its `SIMILAR` group (the run's warning and the planning tools' caveat), its
`T1135` country, its `QUOTE` price lookup. A report, `tjs list` and the
holdings check show `ZYAB.TO` alone. Each matched row's id changes (a row's id is a hash of
its fields, the symbol among them), so a row id you noted (`tjs audit --id`) names nothing
after the re-run; no saved decision is kept by row id: the corporate-action elections
(`manifest.json`) are keyed by the event (its ISINs, date, kind and ratio), a crypto send's decision
(`sends.json`) by its exchange, time, coin (in upper case) and quantity, an `ALLOWLOSS` line
by its date and symbol (read upper case). A year already filed with such a line: `tjs
check-filed` lists what moved
([troubleshooting](troubleshooting-history.md#a-security-shows-twice-once-in-lower-case-zyabto-beside-zyabto-and-a-loss-sold-from-one-is-allowed-although-the-other-was-bought-back-within-30-days)).

**A ticker.map line naming a Canadian listing on another venue names the books' `ROOT.TO`.**
A `QUOTE`, `T1135`, `SIMILAR`, `GLOBAL`, `TOBASE`, `JOURNAL`, `RENAME`, `DISTINCT` or `DELETE`
line naming `ZYAB.NE`, `.CN` or `.VN`, or an undotted preferred series (`ZYPF.PRA.TO`), is read
as every parser books it (`ZYAB.TO`, `ZYPF.PR.A.TO`), as an `EXTRACT` target now is (above).
**Who is affected:** `grep -inE '\.(ne|cn|vn|v)\b|\.pr[a-z]\.' ticker.map`. **What moves on a
re-run:** such a line named a pool only an `EXTRACT` line of that spelling booked; now it
applies to the books' `ZYAB.TO`: a `SIMILAR` group warns about its losses, a `QUOTE` prices
it, a `T1135` line classes it, a rename moves its rows; a rename to `ZYAB.NE` (`TOBASE ZYAB.US
ZYAB.NE`) books into `ZYAB.TO`, the pool of the broker's own rows, which `tjs tips` now names.
A `.V` outside a CAD `EXTRACT` line
may be a class letter and is read as written; where the books hold `ZYAB.TO` and not
`ZYAB.V`, `tjs run` warns that the line does nothing for it
([troubleshooting](troubleshooting.md#warning-tickermap2-similar-zyabv-zyqqto-names-zyabv-a-symbol-the-books-do-not-hold-they-spell-a-tsx-venture-listing-zyabto)).

**Wealthsimple exports are read.** A CSV with Wealthsimple's activities columns
(`activity_type`, `activity_sub_type`, `net_cash_amount`) is now read by a layout taxjson
ships, under any file name. Your own mapping still wins: a sidecar, a `generic_` file with
the folder's `generic.toml`, or a layout of yours that fits. The layout is unverified
against a real export, and says so: every `tjs run` that reads it warns once for each
account, again at the run's end. Compare the account's totals with your statements and
report a difference with the header row and made-up rows, never real ones
([brokers.md](brokers.md#wealthsimple)).

- Interactive Brokers, a combined statement whose two accounts each cancelled (`Ca`) an alike
  trade of an earlier download (TJ-2518): the second account's cancelled trade is no longer
  booked. Run `tjs run`; if that year is closed, `tjs check-filed` names the drift.
- Interactive Brokers: two warrants (or rights) exercised the same day in one currency, with one
  share leg in the statement, now pair by the warrant's root: the share leg goes to its own
  warrant, not to the one listed first (TJ-2537). If the statement held that shape, the first run
  after the upgrade moves the warrant's cost into the right shares' cost, and the ATTENTION line
  names the other warrant. A warrant whose root starts two share listings (`ABCD.WT` with ABC and
  ABCD exercised that day) pairs with the longer, ABCD (TJ-2538): its cost goes into ABCD's shares
  where it was booked as a disposal at 0 with an ATTENTION line, and two blocks of one warrant
  into one listing both pair (TJ-2550). Run `tjs run` and read the parse notes (`warrant ...
  exercised into ...`). RBC Direct refused the file in these shapes: the first now names the
  warrant with no share leg, the others are booked. One shape is now refused by RBC and said
  by IB (New stops, above; TJ-2547).
- A Kraken receipt shared by several fiat legs without `amountusd` (a ledger refid spending, say,
  CAD and USD for one coin) is split by each leg's value through the run's rates, and the parse
  now declares the rates (TJ-2497). If a v0.41.0 `tjs run --fast` kept an older split after a rates
  change (a rate first fetched for the day, the rates refreshed), the first run after the
  upgrade re-splits it: the coin's lots move between the legs (the quantities, and each lot's
  basis in the US engine; the Canadian average-cost pool is the same). Nothing to do but read
  the parse note (`split by amountusd`). From then on every run parses with the rates as they
  are (`--fast` is gone; TJ-2508), and a stablecoin's de-peg note or ATTENTION follows them.
- An Interactive Brokers split whose cash in lieu IB cancelled (`Ca`) in one download of the account
  (TJ-2463, TJ-2471): with no copy of the row left, the books keep one copy of the split at the
  ratio of the shares delivered (they kept two when another download held the split, one taking
  the cancelled fraction); with IB's rebook of the row in the next statement, the split takes the
  rebooked fraction, so the shares after it come out whole (they were short by the fraction). The
  position after the split and its ACB per share can move. Re-run; if that year is closed, compare
  its lock with the new figure.
- An Interactive Brokers option whose contract a corporate action re-listed under a
  six-character root, IB listing one contract id under `ABCDE1` beside `ABCDE` (TJ-2376): its
  opening and its closing or assigned legs are booked under one symbol; they were two, one
  opened and never closed and one closed and never opened. The option's gain, the ACB of
  shares an assignment delivered and a denial on either can move. Re-run; if that year is
  closed, compare its lock with the new figure.
- A Kraken coin-to-coin trade (TJ-2375): the quantity of the coin you paid or received on the
  quote side of the pair is computed on the export's decimal digits, so a figure that showed a
  binary tail (`0.0049900000000000005`) is the export's `0.00499`. That coin's ACB per unit
  can move in its last digits; nothing else does.

#### Cents

**Reports round half up from the figure as taxjson holds it.** Every money figure a command
prints or writes is cut half up now, as the gains files and the forms' cells already were,
not half to even on the binary float (Python's `round()`): a figure read from the gains file
from its four places there (`work/<account>_gains.json`), a figure a report computes from
the shortest decimal of its float. A figure on a half at its last place moves one unit
further from zero on a re-run (a gain of 101.925 is 101.93, not 101.92; a loss of -101.925
is -101.93), a total that adds such figures moves with them, and a figure derived from one
moves at its own last place, even when the total it comes from does not move (a cost per
share of 33.20865 is 33.2087 at four places, with the total cost as it was); nothing else
moves. A figure the gains file holds with a 5 in its third decimal moves the same way. A
total a report adds in float can still sit a cent from its parts, as such a total could
before the upgrade (a `.sum` row's TOTAL_GAIN against its CAP_GAIN + OPT_GAIN), and `tjs
stats`' averages are means of P/Ls already cut to the cent: this release leaves both as they
were.

**What it asks of you.** `tjs compare` against a snapshot saved before the upgrade lists
each moved figure as a change; re-save it with `tjs compare --save NAME`. `tjs compare
filed` on a year closed before the upgrade lists the same cents, the ones `tjs check-filed`
and the next year's carry-in checks pass (they compare in whole cents); `tjs close-year
--force` on such a year can store a closing loss balance a cent from the one the next year
opened from, and names each cent its replaced lock's totals moved. A `.tt` or taxjson.toml
line `tjs slip-audit` suggests can differ by a cent from one it suggested before the
upgrade. A crypto send's fair value can sit a cent above the proceeds of the `.tt` line `tjs
crypto-sends` suggests (the line's figure is as before). `tjs instalments` can move a cent
to a quarter from the one after it, the year's total unchanged, so a quarter paid to the
cent before the upgrade can read MISSED or LATE after it ("Behind by 0.01"). A verdict read
off a printed figure turns with it at a half: `tjs slip-audit`'s ok or differs, `tjs
losers`' and `tjs winners`' sides, a stablecoin send's loss, `tjs instalments`' status, `tjs
watch`'s threshold; `tjs watch --threshold 0` can record one change of a cent on its first
run after the upgrade, with no price moved
([troubleshooting](troubleshooting.md#after-an-upgrade-a-figure-is-a-cent-further-from-zero-than-the-last-version-printed)).

**A row's rounded parts may not add to its rounded whole.** Each figure is cut on its own,
so where two parts of one figure each end in a half cent, both are cut away from zero:
in `tjs wash-sales`, a loss of 407.70 split into 305.775 denied and 101.925 allowed shows
DENIED 305.78 and ALLOWED -101.93, a cent more than the loss. The books hold the parts
exactly; nothing to do.

**The engines compute money exactly.** The gains engines add, divide and compare money as
exact decimals now, not binary floats, and round a figure half up from its exact value. A
figure whose exact value is a half at its 5th decimal can move by 0.0001 on a re-run (the demo
book's gain of 91.2262 is 91.2263), in the gains files and in the trace columns, an inventory
row's `deferred_wash` and `recognised_premium` among them. Where that
move crosses a half cent, or a total adds several, a figure shown in cents moves by one; on a
closed year `tjs check-filed` compares in whole cents and does not report that cent as drift
(`tjs compare filed` lists it)
([troubleshooting](troubleshooting.md#after-an-upgrade-a-gain-a-cost-or-a-trace-column-moved-by-00001-or-a-zero-the-gains-file-wrote--00-is-now-00)).
The US engine's §355 spin-off warning and §356 trace line print their amounts from the exact
value too: one at an exact half of its last place (a half cent in the warning) is a unit up.
A zero in the gains file is written 0.0, where it was sometimes -0.0 (a Canadian short whose
cost is all used, too). Large books take about
5 to 25% longer.

**The T1135's maximum total cost.** `tjs t1135` adds the foreign pools' costs exactly now and
rounds the year's maximum half up to the cent, so every Python shows the same figure. A re-run
can move it by a cent on any Python: where the exact total is a half cent (it rounds up now),
and on 3.10 or 3.11, which added the costs differently. When two days' totals are exactly
equal, the date of the maximum is the first of them. Each symbol's maximum and year-end costs
round half up too, so one at an exact half cent moves up a cent, and with it its country's
total; a threshold's answer moves only for a maximum within a half cent of it ([troubleshooting](troubleshooting-history.md#tjs-t1135-the-years-maximum-total-cost-differs-by-a-cent-on-python-310-or-311-from-312s)).

#### US

**A US filing position's per-row figure.** The `loss_override` note on a gain row of a sale an
`ALLOWLOSS` line claims carries that row's own share of what the wash-sale rule would have
disallowed, its lot's, not the whole fill's: a sale filled from several lots is several rows
with one id, and their shares add up to the record in the gains file's `loss_overrides`. The
record, `tjs run`'s warning and `tjs sum` are unchanged; `tjs form-export`'s row notes and
Form 8949 `filing_position`, `tjs audit` and `tjs wash-sales --explain` show the smaller
per-row figure, and the US `tjs wash-radar` the fill's figure once instead of once per lot. A
lot of the sale that gained carries no note now, so those commands show one note fewer for it.
No gain, basis or total moves
([troubleshooting](troubleshooting-history.md#us-tjs-wash-radar-the-figure-the-rule-would-disallow-gives-for-a-sale-an-allowloss-line-claims-is-twice-what-tjs-run-says)).

- US projects with two or more taxable accounts: run `tjs run` again if
  one account sold a security at a loss and another had bought it in the
  30 days before, then gave those shares up in a merger for shares and
  cash (§356), or exercised those warrants or call options, before the
  loss (an exercised put delivers no shares and changes nothing). More of
  the loss is disallowed now, and the amount is in the basis of the
  shares the other account received; where the merger's cash made a
  gain on those shares, that gain falls by what the higher basis takes
  from it (the merger's row, split at the matched shares) and the new
  shares take the rest (TJ-2700, TJ-2737, TJ-3427).
- US projects with short sales in two or more taxable accounts: run `tjs
  run` again if one account covered a short at a loss and another had
  sold the security short in the 30 days before and covered before that
  loss. The loss is disallowed now and the other account's cover shows
  a lower gain by the same amount; the year's total is unchanged when
  both are in it. A loss that was already disallowed against a short
  still open matches the earlier, covered short first now (the order
  made): the amount moves from the open short's proceeds to that
  cover's row, so the year's gain falls by the amount moved while that
  short stays open past the year end. A new line asks for a manual
  check: "covered ... at a loss that was itself disallowed — not
  matched" (the earlier cover's own loss was disallowed, so it takes no
  amount; said when its turn comes with shares of the loss still
  unmatched, as the long side's "sold ... at a loss that was itself
  disallowed" line is now: fewer of those than before) (TJ-2708).
- US projects with two or more taxable accounts and a wash sale whose
  replacement another account had sold (or, a short, covered) before
  the loss: run `tjs run` again. Where the disallowed amount turned
  that earlier sale or cover into a loss (about two in three of the
  covered-short cases in our generated books, and the long side's the
  same way), that new loss is now tested for a wash sale of its own. If
  the account, or another of yours, bought the security (sold it short)
  in the 61 days around that earlier sale and units are left, the new
  loss is disallowed there and added to that purchase's basis: the
  earlier row's loss shrinks (toward zero, never to a gain), the year's
  total gain rises by the amount deferred, and it comes back when the
  replacement is sold. With no such purchase nothing moves. It can go
  the other way for another row: the newly tested loss takes
  replacement units, so a later loss that had them can come out
  allowed (the disallowed total falls); and when the units it takes
  are a sheltered account's (an IRA's), that part is disallowed for
  good, not deferred, and the total gain rises by it. A filed year is
  left as filed, down a chain of such rows too: the losses booked in
  the later year carry the disallowance. A year you closed with an
  earlier version, with the later loss's amount already in the filed
  sale's cost and that sale's loss allowed, stays exactly as filed
  and nothing is booked for it: an ATTENTION line names the sale, the
  amount that would now be disallowed and the purchase that replaces
  it (sold since, or still held), and says the return may need an
  amendment (Form 1040-X); `tjs check-filed` stays clean. If you amend,
  close that year again with this version so its lock holds the
  disallowance and the replacement takes it: in that year's project
  move `filed/<year>.json` out of the `filed/` folder (keep it: it is
  the record of what you first filed), then `tjs run` and `tjs close-year`
  (with the old lock in place the run keeps the row as first filed,
  and `close-year --force` records it so again). A chain that lies
  wholly inside the filed year is named the same way. One line of the
  run counts the rows tested and says the order they were tested in:
  after the losses already matched, not the order of the sales (Reg.
  §1.1091-1), so a replacement a later loss took first stays with it
  (TJ-3428).
- US projects with dividend compensation paid on a short (IB, whose rows
  state the ex-date): run `tjs run` again if the account sold more of the
  security short between the ex-date and the pay date, or covered a
  short between them. The payment's split among the shorts changes: a
  cover's cost (Form 8949) and the paid compensation in `tjs sum` move by
  the same amount. Rows with no ex-date keep their figures: the run
  says so for a payment with a short sold or covered in the 60 days
  before it, else in one line with a count. A row whose ex-date no
  short was open over no longer adds to a cover's cost (a Warning asks
  you to check the row) (TJ-2709, TJ-3431, TJ-3432).
- US projects with a security's two listings (the native-currency
  books keep them apart): run `tjs run` again if shares were journaled
  into a listing while the account was short it. In holdings, `tjs
  sanity` and the native view the journal covers the short now, and the
  position matches the broker's net; the native view shows the cover's
  gain or loss on the journal's date. The tax books join the listings
  and date that gain on the sale: Form 8949 and the year's taxable
  gains are unchanged (TJ-2738).
- US projects that moved shares between two taxable accounts into one
  that was short the security: run `tjs run` again. The tax books
  change: the moved shares close the short on the move's date at their
  own basis, so the year of the move gains a cover row on Form 8949
  (long-term only when the lot was held more than a year on the day of
  the short sale), the receiving account holds only the rest of the
  moved lots, and its later cover of that short, if the books had one,
  is now a purchase (or covers less). A Warning names the cover on
  every run, with its term. That term reads the delivered lot only:
  if you held other shares of the security on the day of the short
  sale, bought a year or less before it (or after it), §1233(b) can
  make a long-term gain short-term, and shares held over a year can
  make a short-term loss long-term (§1233(d)); taxjson does not read
  them, and §1259 is not modelled. An account's own books (its
  `reports/<account>.sum`) still hold the short beside the moved
  shares, with a note there. A closed
  year whose rows held the move changes with it: `tjs check-filed`
  reports the drift (TJ-3424).

#### Scripts and `--json`

**Every `--json` output carries a top-level `schema_version`**: an integer, 1 where there was
none (`checklist` stays 3, `years` 2, `tips` 2). Only a key is added: a script reading the
documents reads them as before; one comparing a whole document or its exact set of keys sees
the new key. From 1.0.0 the number changes only when a key is renamed, moved or removed, or a
value changes type or meaning ([settings.md](settings.md), "`--json` outputs"). Two values
change with it:

- `tjs form-export --form txf --json` (and `taxjson-form-export --form txf --json`) is
  refused, exit 2 and nothing on stdout:
  `Error: --json does not apply to --form txf (TXF is its own format, not JSON)`. It printed
  the TXF text, not JSON, under a warning. Drop `--json` to print the TXF (`--out FILE`
  writes it); `--form 8949 --json` gives the same rows as JSON
  ([troubleshooting](troubleshooting.md#tjs-form-export---form-txf---json-error---json-does-not-apply-to---form-txf-txf-is-its-own-format-not-json-exit-2)).
- A NaN in a figure of `tjs wash-radar --json`, `tjs harvest --json`, `tjs fees-sum --json` or
  `tjs reconcile-slips --json` is `null`: it was a bare `NaN`, which is not JSON (a strict
  parser refused the whole document; Python's `json` read a float nan). A script that tested
  a figure for NaN tests it for null. The radar's `--json-out` file is unchanged.

**`tjs close-year` exits 2, not 1, when a file or folder it needs cannot be read or
written**, as the exit-code table in docs/commands.md says: "cannot write filed/<year>.json: …"
(filed/ is a file, or it or the project folder cannot be written), "cannot copy … to
inputs/…", "cannot rewrite taxjson.toml: …", "could not read work/…" (a book it locks) and
"the thaw did not finish: …". **What it asks of you:** a script that tested for exit 1 on
these should test for 2. A refusal that is a finding (the books drifted, the lock exists,
the year has not ended) still exits 1. Nothing else changes: nothing was written, as before.

**Keys left out or removed.** `tjs estimate --json` no longer has `carry_back_counted_unmet`:
read `carry_back_unknown` (the carry-back "can't tell", under New stops). Where a carryover
ledger fails or left a taxable account's book out (New stops), a script must allow for that
state:

- `tjs estimate --json` leaves out `losses_carried_back` and `losses_carried_forward`, and adds
  `carry_back_unknown`;
- `tjs handoff` can exit 2, with `carry_unchecked` in its `--json`, where it reported a mismatch;
- `tjs carryover --json` has `missing_books` when it left a book out (gone in the release after v4.0.2: a missing base book stops carryover, exit 2).

**`--json` money is printed exactly.** A money figure in a `--json` output that printed a
float's binary error (80.72999999999999) is its exact decimal (80.73): a total is the exact
sum of its rows, a figure from a quotient or a rate is at 6 places, a price at 8, and `tjs
form-export --json`'s `gain_unrounded` at its 4 again (as in v0.41.0). Each moves by less
than 0.000001; no key, type, `schema_version` or text output changes. Quantities can still
print a float sum's error.

**`tjs t1135 --json`: `filing_required` is `true`, `false` or `null`.** It was always a
boolean, the plain comparison with the threshold; it is now `null` wherever the text gives
no verdict: the classification unresolved (`classification_status` `"unresolved"`), or below
the threshold with `total_settled` false, with a property in `unknown_acb_symbols`, or with
`year_complete` false. Read `null` as "no verdict yet", never as false. The plain comparison
is the new `over_threshold_as_counted`. `simplified_method_available` is `null` unless
`filing_required` is true (it was `true` beside a false `filing_required`), and while the
part is open. New keys: `classification_status` (`"resolved"`, `"verdict_holds"`,
`"unresolved"`), `classification_unresolved_symbols`, `classification_conflicts` (each with
the ticker.map `lines` that settle it), `classification_unknown_cost_symbols`,
`max_total_cost_low`, `max_total_cost_high` and `max_total_cost_high_at_least`;
`review_symbols` can also list a holding counted under one foreign country whose ISIN names
another (New stops, above). `schema_version` stays 1. **What it asks of you:** a script that
took a false `filing_required` as "no T1135 required" tests for `false` itself, not for a
falsy value, and one that wants the comparison reads `over_threshold_as_counted`.
`tjs checklist` reads the same keys.

#### Nothing to do

**A full run clears what it no longer builds.** After the first run of this release, a
full `tjs run` removes the work/ and reports/ files the last run built and this
one does not, saying so (`removed N files the last run built and this one does not`): an
account taken out of taxjson.toml (its stamps and notes too), an export taken out of an
account, a radar for an account that is no longer taxable; only the files taxjson writes, in
work/ and reports/, as it wrote them (one edited since is kept and said: `kept N files the
last run listed and this one does not build`). Nothing to do; to keep a removed account's
last books, copy them out of work/ and reports/ before its first run without it. A removed
account whose books an older taxjson built is still only warned about, as before:
`work/ carries artifacts for account(s) not in taxjson.toml`
([troubleshooting](troubleshooting.md#tjs-run-says-removed-n-files-the-last-run-built-and-this-one-does-not)).

**A marked short beside a denied loss's wait (Canada).** While a short the broker marks was
open and a denied loss's addition waited on the symbol's flat pool for the position a rename,
a merger or an opening balance opens, `tjs list --date` and the year-end snapshot listed the
short as the symbol's pooled row, and the cost timeline's row of the symbol was the short's.
They now list the short on its own row with its account, as a short beside a long, and show
no row for the wait (0 units: no position, as for a book with no short); the cost timeline's
row of the symbol is the wait, 0 units and the deferred amount. A `tjs close-year` record
made for a year end inside such an interval lists the short beside the symbol
(`year_end_shorts`) instead of as it; a year closed before the upgrade holds it in `year_end`,
and `tjs handoff` matches that against the short the opening now holds beside, reporting only
a changed quantity or cost. No figure moves
([troubleshooting](troubleshooting-history.md#canada-while-a-marked-short-of-a-stock-is-open-the-cost-timeline-shows-the-short-as-the-stocks-own-row-and-a-loss-denied-as-superficial-that-waits-for-its-replacement-has-no-row)).

**Fewer repeated warnings from the superficial-loss solver.** The Canadian engine no longer
re-walks the whole book on every pass of its superficial-loss solver; a pass walks on from
the first row its denials changed. Figures, the superficial-loss list and the pass count
(`wash_solver_iterations`) are unchanged. Five warnings printed for one row were printed
once per pass and are now printed once per walk of that row, so a book that took several
passes shows them fewer times: `negative days_held for ...`, `assignment treated as
cash-settled`, `return of capital on ... exceeded the ACB`, `ATTENTION: ... write it as
ASSIGN` and `ATTENTION: ... states no shares per warrant`. Nothing to do.

- Interactive Brokers, in a Canadian project: an ordinary dividend paid the same day as a
  foreign issuer's return of capital (booked as a dividend, s.90(1)) now carries the share
  count and rate from IB's accrual in another currency (it had 0); when the two are alike in
  every number, the one listed second (either) loses its "[fill #2]" mark, which changes its
  row id (TJ-2594). No amount moves; nothing to do.
- `tjs wash-sales --explain`'s ±30-day window table, on a denied loss whose symbol a SPLIT row then renamed
  into a ticker the book already held (TJ-1993): that row's two "pool after" columns show the
  merged holding (they showed the renamed shares alone), and the row's line in the calculation
  trace carries the same figures with the note `RENAMED`. No gain, ACB or denial changes.
- `tjs carryover --on-books` on a closed year shows the books' row, with none of its lock in it (TJ-1559).
- `tjs close-year` relays the warnings of the estimate it builds on, as `amt` and `instalments` do
  (TJ-1434): you may see new `Warning: tjs estimate: ...` lines. The lock is the same.
- `transfers_as_acquisitions = true`: a registered account's custody
  restatement of three or more symbols, with another symbol's longer
  zero-net transfer cluster starting among them, nets without a
  declaration now. Declared counter-TRANSFER pairs you added for it stay
  valid; nothing to do (TJ-2725).
- `tjs sanity` in a Canadian project, a crypto account's holdings file with a USD stablecoin
  row (`USDC.KR`, `asset_type = "crypto"`) (TJ-4950): the row is no longer a difference when
  the books carry no position of the coin; it is left out as a cash row is, with a note
  (`not compared as a coin: USDC (...)`). A sanity step that was red only for such a row turns
  green; `--json` `discrepancies` and `cost.rows` lose the row and `notes` gains one line.
  Nothing is asked of you. (A crypto account's `OPENING` line is refused by the run, so none
  can be there. If you booked the coin with `.tt` BUYSELL lines to clear the old difference,
  the books carry it as a position and sanity compares it as before; the Kraken and Coinbase
  parsers already count the coin as US-dollar cash, so such lines hold it a second time:
  [troubleshooting](troubleshooting-history.md#tjs-sanity-canada-a-usd-stablecoin-row-of-a-crypto-snapshot-symbol--usdckr-asset_type--crypto-is-missing_in_taxjson-and-never-clears-with--1-with-fewer-shares-usdc-bought-before-your-data-step-5b--tjs-opening-crypto-file).)

### v0.41.0

The notes of v0.39.0, v0.40.0 and v0.41.0, which were listed under no heading.

- `reports/<account>_holdings.toml`: no filed figure moves. `trades` now keeps the
  purchases before a move in kind the engine netted, and lists a same-clock sale
  and purchase of a flat symbol whole, so a chart built on it gains those markers.
  A holding that came by transfer has a new `arrivals` list (`date`, `qty`, `kind`);
  a reader that does not know the key is not affected.

- IB: a statement with an execution-id column, holding fills alike in every
  field where one has no id and two or more others have different ids, lost one
  fill to dedup. All are booked now: that year's gains and holdings change on a
  re-run. Other statements do not move (TJ-1269).
- tjs crypto-sends (TJ-1145): if you decided a send in the hour the clocks
  repeat before v0.39.0, that release moved its id, and the decision may now
  be on another send of the same coin and quantity. The listing names those
  ids; check each and re-decide if it is wrong. A wrong one moves a gain.
- Kraken with several trades exports (TJ-1270): gains can change where a sale
  and a rebuy of one coin share a second across two files (a fraction of a
  second apart, or in the hour the clocks repeat): the sale now comes first.
- An option exercised or assigned before an `OPENING` snapshot, its delivery's
  row replaced by the snapshot, and the snapshot smaller than the delivery
  because delivered shares were sold first: a later plain row at exactly the
  strike no longer takes the premium a second time. Its cost falls, and its sale's
  gain rises, by the premium, in that case only (backlog TJ-1332). New warning:
  where the books cannot say whether a plain row at the strike just after a
  snapshot is the delivery, the run says to write it as `ASSIGN` if it is
  (backlog TJ-1325); do so and run again.
- `tjs stats` and `tjs win-rates` only, after a return of capital took part of a
  denied loss off the cost; nothing filed moves. A sale carrying a put's premium
  delivered before a reversal of that return of capital falls by the part the
  reversal hid (TJ-1333). A sale of a spin-off's new shares rises by their part of
  a put's premium (TJ-1274). A US sale by an assigned written call falls by the
  call's premium (TJ-1272). `tjs run`, then read them again.
- A merger held in two broker accounts, with cash in lieu in only one of them,
  is one event in either order. Where it was two, the new position's quantity
  and cost, and the cash-in-lieu gain, move to the delivered share count. The
  election stays; check the year with `tjs check-filed`.
- RBC: a spin-off whose parent had a stock split under a temporary code, in an
  account that traded two listings of the parent, may name another parent
  listing than before (or none, with the warning, when both hold shares). Its
  event id changes with it: elect it again (`tjs elect --pending`).
- An `OPENING` of a new symbol in one account with the rename only in another:
  the T1135 maximum cost (and the year-end cost columns) no longer count the old
  purchase beside the snapshot's shares, so they can fall; `tjs handoff` reads
  the same units. No gain moves. Compare a filed T1135.
- A warrant exercise after a dated `RENAME`, in an account with rows left on the
  old symbol, whose shares arrive under the new symbol: the warrants' cost moves
  from the old symbol's position to the new one's, which moves those positions'
  later gains. Check with `tjs check-filed`.
- Canada, Questrade: an s.86.1 spin-off paid in two broker accounts after the
  parent was sold now cuts the cost of the sales in both accounts, not only the
  last one's. Each sale's cost moves; the year's total moves only when those
  sales fall in two tax years. Check with `tjs check-filed`.
- Questrade: a spin-off posted, reversed and reposted under another symbol now
  books its units under the symbol that kept them, not the reversed one. A
  saved election still applies.
- US projects with crypto: an earlier message told you to record a gift you
  gave as `self`, as though that booked it (TJ-0928). It does not: the coins
  and their basis stay in your books and a later sale of that coin uses them.
  taxjson cannot book a US gift yet (`docs/limits.md`). No figure moves. `tjs
  checklist` now asks about each send recorded as `self`: if one was a gift,
  work out later sales of that coin by hand; if none was, `tjs checklist --done
  crypto-sends`.

- US projects: Form 8949 figures can move on re-run where a rename (a split
  to a new ticker) is stamped later in the day than a trade of the new ticker
  (TJ-1126). That trade now comes after the rename, as though the rename took
  effect at the day's open, so it can close the renamed position instead of
  opening a new one. A plain split and a day with no such trade do not move;
  Canadian figures do not move. A day on which both tickers traded before the
  stamp keeps its figures and gets a `Warning:`.

- A share position sold down to a rest under 1e-6 units that still carries half
  a cent or more of cost is now held (TJ-1062, TJ-1141). It takes a share priced
  in the thousands per unit. The stranded-basis warning goes, the rest shows in
  `tjs list`, and its later sale is realized at its cost, so the gain of that
  year moves; before, the sale opened a tiny short and its gain was in no total.
  Re-run with `tjs run`; a year already filed keeps its lock until
  `tjs close-year --force`. An ordinary share's rounding rest is unchanged.
- A buy the broker codes as closing a short your files do not hold (IB code
  `C`, RBC `COVER SHORT.`) is now flagged (TJ-0844): `tjs run`'s closing list
  names it, and `tjs sum --json` and `tjs form-export --json` report
  `complete: false` with an `unbacked-cover` issue where they said complete.
  This includes a cover dated before the tax year, whose long is still in the
  books' costs. No figure moves until you answer it. Add the older short sale,
  or run `tjs find-missing-history --write-missing-history`, which drafts `.tt`
  `OPENING <date> <SYMBOL> -<qty> cost=unknown`. With that line the cover goes
  to manual reporting, no long is added, and the cost of later sales and the
  year-end holdings change. Compare `tjs sum` before and after; in a closed year
  `tjs check-filed` may report the change.
- Transfer-ins with a stated book value, with a `.tt` purchase of the same
  stock in the account (TJ-1326, TJ-1327, TJ-1340): a re-run can book a
  transfer-in that was `.tt_covers`, and the gain and `tjs list` move, when
  that purchase is replaced by an `OPENING` line dated on or after it, or a
  broker sale really sold it because the units from an `OPENING` line or a
  move of your own had already left. The phantom short goes. `tjs transfers`
  shows the new status; a filed year's lock (`tjs check-filed`) may report
  the change. A `.tt` purchase added on the arrival's date only to work
  around this should be removed.
- The command is `tjs` in every message, report and doc. `taxjson` still runs
  the same program, so scripts and cron jobs keep working; `taxjson.toml`, the
  `taxjson-*` tools and the `TAXJSON_*` variables are unchanged. No figure
  moves. (a) `tjs format --check` and `tjs format-map --check` report your files
  as not formatted until `tjs format --write` and `tjs format-map --write`
  update their comments. Only comments change, but ticker.map counts as an
  input: `tjs compare` names it as changed, and in a closed year `tjs check-filed`
  notes a changed frozen input (the figures still match), so leave a closed year's
  ticker.map as it is.
  (b) `tjs compare` and `tjs compare filed` treat the old and new command name
  in a report as the same, so nothing shows as changed; a plain `diff -r`
  against an older snapshot or filed report does show those lines once. (c) A script reading a message's prefix or the `usage:` line now sees `tjs` there;
  `tjs --version` still prints `taxjson X.Y.Z`.

- Canada, Schedule 3 / superficial-loss figures can move on re-run
  (TJ-0828, TJ-0829, TJ-0654): (a) a loss whose replacement went in kind
  into a plan outside the project and was withdrawn (INKIND lines) before
  day 30 is now allowed; (b) a declared INKIND contribution with another
  transfer-in of the stock in the same account within 10 days now pairs
  with the project's plan, and the plan's own sale clears the replacement;
  (c) a replacement bought in one registered account and moved to another
  registered account in the window, still held on day 30, now denies the
  loss for good, and older units moved into an account that bought and
  sold a replacement in the window no longer deny one. Compare `tjs
  wash-sales` and `tjs sum` before and after; a filed year's lock (`tjs
  check-filed`) may report the change.
- Canada, IB (TJ-0830): an option moved in kind into a registered plan,
  whose IB statement states a contract size other than 100, now replaces
  that many shares, and a denial it caused shrinks accordingly. A
  ticker.map `MULT` line added only to work around this can be removed.
- Transfer-ins (TJ-0823, TJ-0822, TJ-0821): a re-run can change which
  transfer-ins are booked at the broker's stated cost. (a) A second
  transfer-in covered by its own .tt purchase, after a .tt sale of the
  first, is no longer also booked (a phantom holding goes; gain up by the
  duplicate's cost). (b) An arrival covered by a .tt purchase under its
  old ticker plus a RENAME line is no longer booked again. (c) A .tt
  purchase contributed in kind no longer covers a later arrival, so that
  arrival is booked at its stated cost and its sale enters the totals. (d)
  A transfer-in of a listing a DISTINCT line keeps apart from a same-day
  transfer-out of the other listing is booked as an arrival and its sale
  counts. `tjs transfers` shows the new status of each.
- TJ-0832: a purchase line drafted by an older `--write-purchases` for a
  lot bought before a split that another account reports is in post-split
  units. Divide its quantity by the split ratio (the cost stays), then
  `tjs run`. Re-drafting with `--write-purchases --force` gives the right
  line.
- TJ-0819: an `OPENING … cost=unknown` line that an older
  `--write-missing-history` wrote for the new ticker of a broker-marked
  short after a rename should be deleted from
  inputs/<account>/missing_history.tt; the cover's gain then comes back
  into the totals.
- TJ-0825/TJ-0814: if a project already holds two openings of one security
  under spellings ticker.map joins, keep the one with the right cost and
  remove the other. `tjs opening` now refuses to write such a pair.
- Canada, superficial loss: a share loss whose only replacement was a call
  expiring on day 30 of the window, or a call series a split renamed and
  that was sold before day 30, is now allowed. Schedule 3's capital loss
  grows by the amount once denied, and a denial added to a taxable call's
  cost is gone (TJ-0725, TJ-0716). Re-run tjs run.
- Canada, futures: a loss with a long replacement held at day 30 is now
  denied even when another account opened a short in the same contract
  inside the window. The year's loss shrinks, and the replacement's cost
  (and T1135 cost) grows by the denied amount (TJ-0651, TJ-0650).
- Canada, short sales: a broker-marked short (RBC SHORT. / COVER SHORT.,
  IB codes O and C) in one taxable account no longer sells shares another
  account holds. Its gain moves from the year the short opened to the year
  it is covered, and the long shares stay in the year-end holdings and the
  T1135 cost. A year already filed with the old figure may need an
  adjustment (TJ-0721).
- Canada, grant timing: an assignment in one account now retracts that
  account's own written option, not an older one in another account. The
  year of the grant that is retracted, the share ACB and that year's
  option gain can change (TJ-0718). Buy-backs and expiries close their own
  account's write first, which can move a premium between write years on
  Schedule 3.
- Assignments delivered as one stock row for several option contracts now
  fold every premium into the shares (Canada and US). The shares' ACB
  falls by the premium that was missing, and the later sale's gain rises.
  The unconsumed option-assignment warning goes away (TJ-0838).
- Canada: shares delivered December 31 from an exercise whose option close
  is posted in January now count in the December 31 holdings (tjs
  close-year, tjs list --date) and in the T1135 cost at their
  premium-inclusive cost. A T1135 near the threshold can become required
  (TJ-0839).
- RBC merger elected rollover_s_85_1_5 (or US reorg_368, or a sheltered
  account's default) with a cash-in-lieu row dated after the exchange: the
  fraction's sale moves to the payment date. A year-end merger whose cash
  is paid in January moves the fraction's small gain or loss into the next
  year (TJ-0866).
- RBC spin-off cash in lieu repeated across overlapping exports, or
  reversed and re-paid: the s.86.1 fraction sale now covers one payment
  and one fraction; the fraction's gain and the remaining shares' cost
  change (TJ-0755, TJ-0759).
- RBC merger whose cash in lieu sits in a later export: the fraction is
  now sold for the cash; the fraction's gain appears and the new shares'
  cost falls by its share (TJ-0756).
- Event ids change, so elections must be set again with `tjs elect
  --pending`, for: a Questrade spin-off that was merged with another
  parent's on the same dates (TJ-0751); an RBC merger reversed and
  rebooked (now dated on the rebooking, TJ-0763); RBC share-class
  reorganizations that were paired across classes (TJ-0757); an RBC
  spin-off whose parent was the SEC# code after a stock split (now the
  parent's ticker, TJ-0764); an RBC spin-off a cross-currency reversal had
  replaced (TJ-0762).
- tjs fx-cash --ledger v2 (Canada): a year with a gain or loss on repaying
  a foreign-currency debt (the ON DEBT column) reports a different
  REPORTABLE figure on a re-run. The $200 now applies only to the gain on
  currency, and the gain on debts counts in full. Own currency that an own
  move uses to repay a debt now needs that day's FX rate. Without one the
  ledger is NOT COMPUTED ('no USD rate on file'), as an overdraft already
  is (TJ-0724).
- tjs fx-cash --ledger v2 and tjs t1135: a year with an own move that the
  receiving broker booked a few days before the sending one changes on a
  re-run. The FX gain and the year-end pool can drop (a phantom pool after
  a debt repayment), and the T1135 cash maximum no longer counts those
  units in both accounts (TJ-0717).
- tjs t1135 with tax_date = "trade": the year-end (and maximum) cost of
  foreign cash changes on a re-run when an account had a receipt or
  payment traded in the year and settled after it, because every account
  is now at the trade-date pool's average (TJ-0720).
- tjs fx-cash --ledger v2: a year with overlapping exports of one account
  (a year's statement plus a year-to-date one) and two equal conversions
  on one day may change by a commission on a re-run (TJ-0860).
- tjs fx-cash --ledger v2: a year whose ledger refused, or crashed with
  ZeroDivisionError, over a small Forex order whose commission took all it
  bought, or over a broker's cash return of capital, may now compute a
  figure (TJ-0722, TJ-0846).
- tjs fx-cash --ledger v2: two `CASHOPEN <Jan 1> CAD` lines (base
  currency) for one book are now refused, and the ledger is NOT COMPUTED
  until one is deleted. Delete the wrong line (TJ-0840).
- tjs fx-cash --ledger v2: a year after one in which an account of a
  broker had no export may now carry a balance that was dropped before.
  The opening pool and year-end figures change on a re-run (TJ-0834).
- tjs close-year with ledger v2: a year whose own move is still in transit
  at Dec 31 (its arrival in the books) now computes, and its lock records
  `fx_cash_v2.transit`. An older release reading that lock ignores the key
  and refuses the January arrival, so use this release for the next year
  (TJ-0656).
- Kraken: run `tjs run` again if a Kraken trades export has maker fills
  with a negative fee. Each such fill's cost (a buy) or proceeds (a sale)
  moves by twice the rebate, in your favour (TJ-0749).
- Kraken: with an older and a newer ledger export of the same period, a
  coin-for-coin swap whose older copy had no amountusd is now valued at
  the broker's amountusd instead of a daily close, so its gain can move
  (TJ-0738).
- Kraken: a sale and a rebuy of one coin within the same second, in a
  trades export listed newest first, now replay sale-first. The gain and
  the cost of the remaining coins can move (TJ-0746).
- FX on cash (v2), Kraken: a conversion split across two ledger exports
  now uses the CAD paid as the cost of the currency bought, so the
  realized FX gain can move. A Kraken account with several ledger exports
  of one year that was NOT COMPUTED over a false opening balance may now
  compute; remove any CASHOPEN line added only to satisfy that false
  opening (TJ-0861, TJ-0888).
- FX-on-cash ledger v2 (opt-in): a re-run can change the figures of a year
  with IB Forex fills at the Trade level only (TJ-0858), several Forex
  fills of one day listed out of clock order (TJ-0859), a cancelled (`Ca`)
  Forex order (TJ-0743), or a commission refund dated after its trade
  (TJ-0748).
- IB trades: a trade cancelled in full whose commission IB did not refund
  now leaves a FEE row. It shows in `tjs fees`, and the cash ledger now
  reconciles (TJ-0742).
- IB combined-accounts statements: a commission refund naming its account
  now lowers that trade's cost, so the year's gain can change by the
  refund (TJ-0740).
- IB overlapping statements with several refunds of one trade: a purchase
  booked twice is now booked once, so gains and holdings can change on a
  re-run (TJ-0760).
- A trade that has a commission refund folded into it now carries a
  `commission_refunds` field in work/ JSON and `--json` outputs. The field
  is evidence only and is not part of the row id.
- taxjson-fetch, IBKR Flex (TJ-0869): in a single-folder project, `tjs
  fetch` now refuses to replace ib_flex.csv when the new download drops
  dates before the tax year or up to 37 days after it. Before, it refused
  only for the year's own dates. The download is saved as ib_flex.csv.new.
  Widen the Flex query's period to cover the dates named (for example Jan
  1 of the year to Jan 31 of the next), or move ib_flex.csv aside to
  accept the new file. If an earlier fetch already dropped a January
  repurchase, restore it from ib_flex.csv.bak and re-run: a denied
  superficial loss comes back (the year's gain moves).
- taxjson-fetch, IBKR Flex (TJ-0867): a Flex query that covers several
  accounts (a combined statement) is now refused. Scope it to one account
  per taxjson account.
- taxjson-fetch, Questrade --positions (TJ-0857, TJ-0880): re-run `tjs
  fetch --positions`. An option with a ticker.map MULT line now carries
  that multiplier, so its snapshot cost in `tjs sanity` / `tjs opening`
  changes (for example tenfold for a mini). An open option whose series
  the books also hold on the other listing may change suffix and currency,
  or lose its currency with a note.
- taxjson-fetch, Questrade (TJ-0885): a symlinked token path now rotates
  the shared target. Anyone whose link was already replaced by a separate
  file should copy the newer token over the shared file and restore the
  link.
- Re-run `tjs run` to refresh `reports/<account>_holdings.toml`. Nothing
  filed changes. Its `trades` arrays can change: a round closed before a
  same-day split, or before a same-settlement-day rebuy in a US project,
  is no longer listed, and an opening balance no longer appears as a BUY
  on its snapshot date. A holding of unknown cost under the dust threshold
  (0.001 units, or 1e-6 for a crypto account) but at least a millionth of
  a unit now appears with `cost_unknown = true`; before, it was left out.
- `taxjson-export` with a holdings TOML as input, used on its own (`tjs
  run` never does this): the output gains `[meta] as_of`, the input
  snapshot's day. A holding with no cost field is now `cost_unknown =
  true` instead of `total_cost = 0.0`. A Questrade `average_entry_price`
  gives the cost. `asset_type = "cash"` lines are no longer written as
  holdings. `--map` GLOBAL renames now apply. The base_* and cost_source
  fields are kept. Two new refusals (exit 2): snapshots of different days
  in one call (export them one at a time), and a `[meta] holdings_count`
  that differs from the number of `[[holding]]` tables. The snapshot
  readers (`tjs sanity`, `tjs opening`, and portoml, which ignores unknown
  keys) read the new `as_of` key as the positions' date.
- tjs reconcile-slips can now fail, with no change to any figure in the
  books, where it used to pass: a slip CSV with a duplicated amount column
  (exit 2); a slip quantity of 0; an option strike finer than 0.001; a
  cover of a short sale that is not in your files (UNKNOWN_PROCEEDS); and,
  under grant timing, an option written this year that expired by the year
  end, or a buy-back of an earlier year's write, with no slip row
  (MISSING_FROM_SLIP). Fix the slip CSV or add the broker's row; checklist
  step t5008 shows these.
- The reconcile-slips --json counts gain a key, `unknown_proceeds`, which
  is always present.
- `tjs stats` and `tjs win-rates` figures can change (review views only;
  no filed figure moves). Assigned-option premiums now come out of share
  trades differently in these cases: two same-day assignments, pools
  shared across accounts, negative net premiums, fees on assignment rows,
  and Canadian spin-offs. A custody round-trip of a written option now
  counts its trade. A buy-back partly of pre-data contracts is now counted
  as unknown-cost instead of a trade. For the spin-off case, run `tjs run`
  once so work/ has the cost timeline the view reads.
- option-yield figures can change after a re-run (planning numbers only,
  nothing filed): a class share's options now use the shares' cost as
  their capital (TJ-0910), so the yield can drop a lot; shares held partly
  at an unknown cost now give no yield (TJ-0774); a futures option series
  with its multiplier on one row only now has the right notional
  (TJ-0694); an expiry with a fee is counted as expired instead of bought
  back (TJ-0790).
- The option-yield / win-rates filter `SYN` no longer selects the class
  share SYN.B.US: give `SYN.B` (TJ-0692).
- ccd-sum (grant timing): CLOSES / QTY can change. A narrow window now
  counts an expiry that falls inside it (TJ-0778), and a renamed write
  that was bought back no longer adds an extra close (TJ-0903).
  winners/losers CLOSES follow renames too. Gains and premiums are
  unchanged.
- An account named like a period (for example `2025`) is still read as the
  period when given alone, now with a warning: give a period before it
  (`all 2025`, `tax_year 2025`) to select the account (TJ-0909).
- JSON additions: option-yield rows, parts and totals have
  `shares_cost_unknown`; list rows have `unknown_cost` and list totals
  `unknown_cost_positions`; shares rows have `unknown_cost`.
- tjs edge-cases --json: a year_boundary.option_expiries row for an
  assignment now carries `settlement` ("cash" or "physical"), and its
  `lands_in` can be null when no share leg falls within 7 days of the
  assignment (the text shows LANDS IN '-'). A script that reads lands_in
  as an integer should allow null. No figure the return reports changes.
- Canada, minimum tax carryover (TJ-0719): in a year with foreign
  dividends credited and a carryover larger than the old limit, more
  carryover is recovered and less lapses or carries forward, the foreign
  tax credit falls, and `estimated_tax_with_amt` (and `tjs amt`'s
  carried-forward figure) falls. A year closed by an older release
  recorded the old recovery in filed/<year>.json: re-close it (`tjs
  close-year --force`) or enter the carryover from the notice of
  assessment in [estimate] amt_carryover. `amt.headroom` is unchanged; the
  new limit is `amt.recovery_limit`.
- Canada, line 40427 (TJ-0653): `--json` `amt.carryover.recovered_federal`
  and the lock's `carryforwards.minimum_tax.recovered_federal` are now the
  nominal credit, not the federal tax drop; the drop is
  `recovered_federal_tax`. `recovered_provincial_surtax` is the surtax
  itself, and the foreign tax credit the lower tax limits is
  `recovered_credits_reduced`. `recovered` (the total tax drop) and every
  tax figure are unchanged. A script that read `recovered_federal` as the
  tax drop should read `recovered_federal_tax`.
- Canada, eligible dividend compensation (TJ-0727): where the year's
  eligible dividends net of compensation paid on a short are negative, the
  estimate (and plot-tax and the AMT check) rises by the saving it showed.
  The new `--json` keys are `eligible_dividends` and
  `eligible_compensation_excess`.
- Canada, issuer country (TJ-0726): for a security whose dividends carry
  ISINs of both countries, the estimate, the foreign tax credit and
  plot-tax move: each payment now follows its own issuer country.
- Canada, unpaired withholding (TJ-0715): where one account names a
  security on its TAX rows and another account has TAX rows naming no
  security on the same security's dividends, the credit rises and the
  estimated tax falls (up to 15% of the second account's dividends, within
  the security's ceiling).
- plot-tax (TJ-0783): no figure changes. The JSON gains
  `unknown_cost_routed`, `unknown_cost_included` and `complete`.
- `tjs migrate --to-years` now stops, with nothing moved, when
  taxjson.toml or .gitignore is read-only (and .gitignore still needs its
  `exports/` line), when taxjson.toml is a symlink leaving the project, or
  when an account is named `slips`. Run `chmod u+w` on the file, replace
  the outside link with a copy, or rename the account and its inputs
  folder. Then run it again. No figures move.
- `tjs align` and `tjs years --diff` now compare a `holdings_dir` inside
  each year's own folder as that year's own (`"../2025/snapshots"` in
  2025/ is shown and brought over as `"snapshots"`). A 2026 started by an
  older `new-year` from such a year: set `holdings_dir = "snapshots"` in
  2026/taxjson.toml and make that folder.
- tjs sanity exits 2 instead of 1 for a holdings TOML it cannot read as a
  snapshot: no [[holding]] array, a [[holding]] row with no quantity, a
  quantity that is not a finite number, a quantity with no symbol, or an
  entry that is not a table. Scripts that treated exit 1 as 'positions
  differ' now see these as input errors. The Error names the file from the
  project (holdings/NAME.toml). (TJ-0643)
- tjs sanity may list INCOME ON SHARES THE BOOKS DO NOT HOLD rows it did
  not list before: pre-September-2017 dividends on purchases too late for
  the T+3 cycle, and any project with no holdings snapshot. These rows are
  informational; exit code and clean are unchanged. (TJ-0815, TJ-0826,
  TJ-0688)
- tjs sanity --json may show a COST row as 'n/a' where it said match or
  differs before: a position with cost=unknown, or a dated snapshot whose
  pooled ACB another account moved after its date. A contract matched by
  its underlying may now show a cost difference where it said 'not
  compared'. Informational only. (TJ-0818, TJ-0817, TJ-0813)
- Settlement (TJ-0833): a US or Canadian share traded before 1995-06-07
  whose export prints no settlement date now settles T+5 instead of T+3.
  Its foreign-currency cost is converted at the later day's rate, so the
  ACB and later gains of such long-held positions can change. Re-run `tjs
  run` and compare; a printed settle date is used as before.
- Exit codes (TJ-0644): with no gains files in work/, sum, estimate,
  plot-tax, shares, list, gains, leaps, leaps-sum, ccd-sum, winners and
  losers now exit 2 instead of 1. A script that tested for 1 should test
  for 2 (or for non-zero).
- Exit code (TJ-0645, TJ-0684): carryover's refusal of a damaged
  work/<account>_base.json under [[capital_gains_dividends]], and `list
  --date`'s refusal of a damaged cost timeline, now exit 2 instead of 1.
- Readiness (TJ-0824): `sum --json` / `form-export --json` readiness can
  now be incomplete with an `unconsumed-premium` issue, and the
  checklist's form-export step needs attention, where an assignment's
  stock delivery is missing. Add the delivery rows and re-run. A consumer
  of the readiness kinds should accept the new kind.
- US projects: a sale between a stock dividend's ex-dividend date and its
  pay date, with a split or a ticker change in between, gives up more of
  its cost to the new shares: its gain and the held shares' basis change
  (TJ-0647, TJ-0648). Re-run `tjs run`.
- Canada: a position under a millionth of a share that carries a cent or
  more of cost now appears in `tjs list`, the inventory and the T1135 cost
  amount; after a consolidation into such a fraction its later sale
  realizes a gain where none was booked and the 'stranded basis' warning
  goes away (TJ-0649).
- Canada: a hand-entered ADJUST with record= and no type=roc now lowers
  the ACB on its record date: a sale between the record date and the pay
  date (often across a year end) changes, and its gain can move between
  years (TJ-0655). Check a year already filed with such a line.
- Canada: an IB 'Payment in Lieu of Dividend ... (Return of Capital)' on a
  Canadian corporation's share moves from dividends (divs-sum, gross-up
  and credit) to ordinary payments in lieu (dil-sum); the estimated tax on
  it rises (TJ-0729). Re-run `tjs run` so the parse records the label.
- US projects: §355 spin-off shares received with a $0 allocation now
  carry the parent's purchase dates; their sale's term can change from
  short to long (TJ-0723).
- US projects with single-stock or other security futures: add `SECFUT
  ROOT` to ticker.map to take them off Form 6781's 60/40 and onto Form
  8949 with their own term; without the line nothing changes (TJ-0730).
- US projects: a short covered within 45 days of the short sale, with
  dividend compensation paid while it was open, has that payment in its
  cost (gain lower, the payment no longer negative ordinary income); the
  estimate stops subtracting other paid compensation (it reports
  pil_paid_not_deducted). Estimated tax and Form 8949 figures of such
  years change (TJ-0728).
- Taxable spin-offs (taxable_deemed_dividend, taxable_distribution_301):
  the dividend is now on the parent's ticker. For a foreign parent with
  Canadian new shares, the estimate moves income from Canadian eligible to
  foreign dividends (no gross-up or credit; the tax rises), `tjs t1135`
  adds the income to the parent, and `tjs divs-sum` lists it under the
  parent. Re-run `tjs run` (TJ-0658).
- rollover_s_86_1 spin-offs of a parent sold before the distribution: the
  gain moves from the distribution year (a gain with proceeds 0) to the
  year of the sale, whose cost drops by the allocated amount. If that
  year's return is already filed, it needs an adjustment; the run's note
  names the sale dates (TJ-0842).
- IB spin-offs and mergers that delivered less than 0.01 share in total
  are now booked: a new position appears, and under rollover_s_86_1 the
  parent's cost drops by the allocated amount (TJ-0841).
- IB: a merger that one account's cancellation used to hide is now offered
  for election, and `tjs run` stops (exit 3) until it is elected
  (TJ-0752).
- IB: an earlier listing journal that was folded into a later merger is
  now its own event. The merger's event id changes (its target is now the
  merger's own listing), so both the merger and the journal ask for an
  election again (TJ-0754).
- IB split-ups held in two accounts: the phantom spin-off of the
  continuing company into itself is gone, and any election saved for it is
  no longer used. The merger and spin-off quantities now cover both
  accounts (TJ-0753).
- IB spin-offs delivered in two rows on one day: the shares and the
  dividend (or allocated cost) now cover both deliveries (TJ-0758).
- TJ-0696: after upgrading, run `tjs run` again. In a project with two or
  more taxable accounts holding one security whose split or rename only
  one account's export reports, the other accounts' per-account holdings
  (`tjs list`, `tjs list ACCOUNT DATE`, `tjs sanity`,
  reports/<account>_holdings.toml, the <account>_wash.sum inventory)
  change: their quantity takes the split and their share of the pool's
  cost rises to match. The pool's total cost, every gain and every filed
  figure are unchanged.
- TJ-0852: `tjs renames` (and its `--json` `carried.book_cost`) can show a
  different book cost for shares delivered by an assigned put (lower, by
  the premium) or an exercised call (higher, by its cost). It now matches
  what `tjs list` and the books carry. Filed figures are unchanged.
- TJ-0851: `tjs renames ACCOUNT --json` now lists only that account under
  `accounts` and `carried`. A script that read other accounts' rows from
  an account-filtered report must call `tjs renames --json` without an
  account.
- Canada, fx_cash_ledger = "v2", Coinbase: currency gains move after a
  re-run when the exports hold USDC (or another USD stablecoin) Converted
  to or from a coin (TJ-0916), a Coinbase One subscription paid in USD or
  USDC (TJ-0870), or two exports with distinct IDs but otherwise identical
  cash rows (TJ-0865). A `CASHMOVE … spot` line added by hand for a
  Convert's stablecoin leg or a subscription is now counted twice: remove
  it.
- tjs crypto-sends (Canada): a stablecoin send's currency gain can move.
  An arrival of another stablecoin after a `self` send is now new money
  (TJ-0652), and a Kraken conversion split across two yearly exports now
  keeps its CAD cost (TJ-0667).
- tjs crypto-sends: two sends of one coin and quantity in the same second
  (ids ending `-1` and `-1-2`) are now numbered in the broker's id order.
  Once after upgrading, check the decisions of such pairs: one saved under
  the old row order may now name the other send (TJ-0663).
- taxjson-fill-crypto: a price an older release cached from the wrong
  Yahoo candle stays in ~/.crypto_price_cache.json. To refresh it, delete
  the cache file and run `tjs run` online (TJ-0744).
- Crypto rows in the fall-back repeated hour (early November in Toronto)
  show compressed local times. A sale and a rebuy in that hour can change
  gains after a re-run (TJ-0747). The transfer sidecar now records its
  input file names; sidecars from older releases are checked by time alone
  until the next `tjs run` (TJ-0671).
- FX (TJ-0843): a project whose rates use Yahoo Finance (a currency the
  Bank of Canada does not publish, or a US project's rates) may now stop
  with "no exchange rate for N row(s)" for a row whose only rate is 13 to
  19 days old. Older releases used a stale rate for such a row; the rules
  say 12 days at most. Fix: enter that row in the base currency at its
  date's rate as a .tt line. The rates file is rebuilt once its newest
  rate is more than 3 days old; delete work/to_base.csv to rebuild it at
  once.
- Futures (TJ-0745): only books converted twice with the stand-alone
  taxjson-convert-currency (USD to EUR, then EUR to CAD) are affected. For
  a contract held in two taxable accounts, the Canadian pooled gain moves
  to what a direct conversion gives. Convert the books again. `tjs
  run` converts once and is not affected.
- taxjson-audit (TJ-0773) takes a new optional `--effective-map PATH`, the
  run's work/ticker.map.effective. `tjs audit` passes it on its own; only
  someone who calls taxjson-audit by hand needs to add it.
- Windowed views outside the tax year (`stats all`, `stats 2y`, `win-rates
  all`, `winners all`, `losers 2023`, `ccd-sum`, `leaps`, `leaps-sum`,
  `--all-history`) in a project with two or more taxable accounts holding
  the same security: gains change to use the cost pooled across those
  accounts (as the tax year's books do), and superficial-loss / wash-sale
  denials now span those taxable accounts. The `--json` `basis` value
  "denials within each account, full history" is now "denials among
  taxable accounts, full history". Filed figures do not change. The views
  rebuild the work/<account>_gains_all.json files on their own the next
  time they run.
- `tjs handoff` can now exit 1 with a 'missed' item for a Dec-31
  straddling sale that an earlier release cleared against another
  account's same-size sale: add the sale to that account's inputs.
- In a year folder whose prior year was closed as a single folder and then
  moved by `migrate --to-years`, a deleted prior-year lock now stops `tjs
  estimate`, `amt`, `carryover`, `handoff` and `fx-cash --ledger v2` with
  'the 2024 close-year lock is missing, while the 2024 project holds the
  reports close-year kept as filed'. Restore filed/<year>.json, or close
  that year again.
- IB trade dates change on a re-run for: Cboe evening-session index
  options traded on a weekday the exchange was closed; Montreal Exchange
  futures traded from 20:00 ET; CME fills from May 29, 2026 that fall
  after 17:00 ET, on a weekend or on a holiday. Each moves to the next
  trading day (time 00:00:00, broker_time keeps IB's stamp). Its
  settlement date and exchange-rate date move with it, and a December 31
  evening fill can move into January, which changes the year it is in.
- IB fills on Asia-Pacific exchanges (AUD, HKD, JPY, SGD, CNH and NZD
  rows) now carry the exchange's local time even when the date is
  unchanged. Their time changes, and so does their transaction id, which
  includes the time. Same-day fills can reorder, which can change lot
  matching and short detection.
- IB dividends, withholding and return of capital on an interlisted ticker
  (for example a .US and a .TO listing) can move to a different listing on
  a re-run: when the other listing was only day-traded or sold short
  later, or the income sits in a statement of its own. Canadian deemed
  gains on an empty pool can disappear, and the held listing's ACB
  changes. Re-run `tjs run` and review the year's figures.
- Generic importer, option rows with a ticker.map MULT line (or a mini
  whose amounts show x10): cost, proceeds and gains move to the declared
  contract size; re-run tjs run and compare tjs sum (TJ-0863).
- Generic importer, a zero-price sale or $0 option expiry whose amount
  equals its commission: the fee is now a cost of the disposition (the
  loss grows by twice the fee), and a Dec-31 expiry's loss moves back into
  that year (TJ-0731, TJ-0732).
- Generic importer, mappings whose [formats] date includes a time: trades
  now carry the stated time; a same-day sale and rebuy listed newest first
  can change its gain and superficial-loss result (TJ-0734).
- Generic importer, futures: a row whose fee or rebate exceeds its amount
  in a file of unsigned amounts is now refused; export the amount signed
  (negative = paid) or enter the fill in a .tt file. Futures gross_amount
  (display only) is now the notional's magnitude (TJ-0668).
- Merged books with two accounts' same-day dividends of one security:
  DIVIDEND net_amount and the TAX row's quantity and per-share price
  change; gross dividends and the total withheld do not (TJ-0736).
- taxjson-xlsx-to-csv: a workbook with uncalculated formula cells is now
  refused; open it in a spreadsheet program, recalculate, save and convert
  again (TJ-0737).
- RBC Direct: an in-kind reinvested distribution ('Reinvest @ $p') whose
  description gives a December record date and a January pay date moves
  into the record date's year after `tjs run`. The income on the year's
  return can change (TJ-0741).
- Questrade: a reinvestment (or stock dividend, or cash in lieu) and its
  reversal that were refused because their Symbol cells differed now both
  drop out: run `tjs run` again (TJ-0761).
- Questrade and RBC Direct: a split ratio that was inverted is corrected
  after `tjs run`, so gains, positions and ACB change. This happened in
  three cases: an overlapping Questrade download repeating earlier sales,
  an earlier split on a short position, or two broker accounts under
  combined_broker_accounts on opposite sides of one security (TJ-0664,
  TJ-0665, TJ-0672).
- T1135 figures can move on re-run. A property's INCOME rises where
  negative payments in lieu were paid on a short of it (TJ-0837).
  `max_total_cost` and the filing verdict can rise where an account with a
  foreign `custodian_country` bought and sold Canadian shares within one
  day (TJ-0646). The total can turn NOT SETTLED (checklist t1135 step:
  attention) where the FX-on-cash ledger v2 refuses before walking an
  account's cash, until the problem `tjs fx-cash --ledger v2` names (often
  a missing CASHBOOK line) is fixed (TJ-0657). If you copied T1135 figures
  to a filed return, compare.
- .tt files written by taxjson-convert-tt or copied from `tjs events` can
  now carry new tokens: `symbol=` on INTEREST lines, and
  `type=futures_settlement settle=...` on settled futures lines. An older
  taxjson refuses these lines. A book converted to .tt with an earlier
  release lost those facts (a bond coupon became cash interest; settled
  futures became raw fills), and income rows exported on the settle basis
  took their settlement date: convert such books again from the JSON.
- taxjson-t1135 used on its own: `--cash` now has to be the document for
  the same `--year` and base currency (exit 2 otherwise). `tjs t1135`
  builds it correctly.
- The engine cost timeline (taxjson-gains --cost-timeline FILE, Canada)
  has a new top-level key `row_ids`, one book row id per step. Readers
  that zip `fields` with `rows` are unaffected.
- tjs slip-audit can now give attention or incomplete (exit 1) where an
  older release said ok: (1) a fund's return of capital differs from its
  T3's while the account total agrees (security-differs); (2) an IB
  payment's components do not add up to its Summary row (not_compared kind
  report-mismatch). The checklist's t5-t3 step then shows as not done.
- Projects with status = "amended" typed in slips.toml: the original is
  now left out of the comparison. A slip-audit that showed the two added
  (and a difference) now compares the amended slip alone.
- Re-run tjs slip-audit before applying return-of-capital suggestions
  taken from an older release when a fund's T3 has both a box 42 and a
  [[slip.line]] of the same fund (TJ-0791: the old draft doubled the ROC),
  when a [[slip.line]] carries a date (TJ-0792), or when IB's report
  covers a trust distribution with a record date (TJ-0794). The older
  drafts could put the return of capital on the wrong date, or count it
  twice, which moves the ACB and the gain on a later sale once applied.
  The figures taxjson computes from the books do not change until the user
  changes the books.
- slip-audit --json: new not_compared kinds amended-slip and
  report-mismatch, new issue kind security-differs, and a roc_status key
  on securities[] records (schema_version stays 1; keys only added).
- `tjs stats` / `tjs win-rates` (planning views only; no filed figure
  changes): the share-trade P/L, win counts and NET_P/L can change for an
  assigned put whose delivered shares were later grown by a stock dividend
  (US), sold after older shares (US FIFO) or moved to another of your own
  accounts (US); for an assigned call that opened or partly opened a short
  (both countries); for options sized by a ticker.map MULT line; and, in
  Canada, for an option series split on a day with an earlier trade of the
  new series. No `tjs run` is needed: the views read the existing work/
  files.
- `tjs option-yield`: a project whose ticker.map has MULT lines now uses
  them for the contract size, so the notional, capital and yield of those
  options change (they were 100/N times off).
- Re-run `tjs run` once: the converted books (work/*_base.json) now record
  each foreign-currency row's trade currency (`trade_currency`). Until
  they are rebuilt, the wash radar dates a TSX US-dollar unit on the TSX's
  days alone, and around a US-only holiday its sell-by date can be a day
  late (backlog TJ-0713).
- Planning dates can move: a US-dollar trade of a Canadian listing
  (sell-by one day earlier, re-entry one day earlier around US-only
  holidays), and a bare ticker (no market suffix) traded in a currency
  other than the base one, which is now planned on its trade currency's
  calendar (backlog TJ-0713).
- Planning verdicts that change: sell-check can now say UNSAFE (exit 1)
  beside a superficial loss whose rescue date has passed, when a
  registered account's recent buy would deny a new loss sale (TJ-0775). A
  fractional position under 0.01 units bought in the past 30 days can now
  show as LOCKED or UNSAFE (TJ-0899). US buy-check can now say SAFE*
  instead of UNSAFE for a WASHED row whose remaining loss is a short cover
  (TJ-0681). The wash radar's --json rows gain a `forward` key (null
  unless a settled VIOLATION has a forward view).
- tjs harvest: harvestable 'now' falls for a VIOLATION backed by
  registered-account buys (those units move to their age-out bucket). A
  holding with unknown cost leaves the rows and totals and is listed under
  omitted. A holding with a QUOTE ratio other than 1 changes value and
  unrealized result, and price_base is now per book share (new JSON field
  quote_ratio).
- tjs watch --harvest: the state file gains a harvest_omitted list. The
  first run after upgrading compares as before; after that, a run that
  leaves out a position the baseline valued keeps the baseline and warns
  instead of reporting a change.
- tjs div-estimate: a payer whose latest payment was an off-cycle special
  shows its regular frequency, next date and amount, and is listed to
  check with an 'off the <frequency> schedule' flag.
- tjs fees-sum: %NOTNL moves slightly for hand-entered (.tt) trades and
  for zero-price assignments; NON-OPTION now includes futures commissions.
  TOTAL is unchanged.
- TJ-0895: an unknown-cost sale whose net proceeds are below zero now
  shows them signed in MANUAL REPORTING, the CSV `MANUAL` row and `--json`
  `manual_proceeds`. Report it by hand with proceeds 0 and the commission
  as outlays.
- TJ-0896 (US): `tjs carryover` can now show a lower carryover, with rows
  for the years after the last sale year up to the project year. Check the
  carryover entered on the return.
- TJ-0898 (Canada): to have a closed year's T5 box 18 capital-gains
  dividends count in the next year's carry-back room, run `tjs close-year
  --force` in that year's project once, so its lock records `slip_gains`.
  Locks without it behave as before.
- TJ-0904: scripts that call the standalone `taxjson-carryover
  --filed-lock YEAR=PATH` with a YEAR other than the lock's now stop with
  exit 2. Give each lock with its own year.
- TJ-0901: the standalone `taxjson-form-export` without `--year` may now
  label a form with an earlier year than before (the files' own year).
- TJ-0889/TJ-0693: `tjs cash` text and `--json` `tt` lines can now end
  with `at=<book>`. A positive cash flow is now `#CREDIT` and goes in
  `totals.credits`, and `totals.fees` no longer counts it.
- Redacted copies: run `tjs redact --force` again over a copy made by an
  older release if its taxjson.toml used TOML escapes in account /
  query_id values, or if a settings file's comments named a folder of this
  computer. The new copy has placeholders and `<redacted path>` there.
- Installer: an install whose checkout sits on a newer vX.Y.Z tag that is
  not an annotated release on main (a tag made by hand) moves to its
  channel's release on the next installer run; pin a version with
  --channel vX.Y.Z to choose one.
- Installer: a channels.json on main that is not exactly {"stable":
  "vX.Y.Z", "beta": "vX.Y.Z"} now stops the stable / beta install with an
  error instead of picking a release from it; --channel vX.Y.Z or
  --channel latest still installs.
- RENAME lines of one change more than seven days apart, joined into one
  event by a line between them, now stop the run with 'one change has one
  date'. Keep the one line with the date the change took effect (TJ-0941).
- `tjs format-map --write` in a project whose crypto account (or an
  account of the other kind) has exports but no work/<account>_base.json
  now asks for `tjs run` first. After an older release moved a crypto
  RENAME into the securities account's renames.tt, move that line to the
  crypto account's file and run again (TJ-0940).
- A tobase.map pair added back by an older `update-tobase-map --write`
  after you deleted it: delete it again, or comment it out to opt out for
  good. A pair wrongly recorded as '# removed:': delete that comment and
  update again (TJ-0945).
- `tjs run` while `tjs close-year` is running now stops. The busy
  message now reads 'another `tjs run` (or `tjs close-year`) is in
  progress in this project' (TJ-0924).
- A project that a failed close on an older release left frozen ('Nothing
  was written', yet taxjson.toml's inputs_dir commented out and copies in
  the year's inputs/): restore taxjson.toml from git or its backup, delete
  the copies, fix filed/, then close again (TJ-0917).
- No figures move: these fixes change refusals, warnings and staleness
  only.
- Canada, in-kind contributions declared with an INKIND line: the
  registered plan's acquisition for the superficial-loss rule is now on
  the line's date, not the plan's posting date. A loss sold up to 30 days
  before the line's date can now be denied (for good when the plan holds
  the shares at day 30). Re-run `tjs run`. If the plan really acquired the
  shares on its posting date, date the INKIND line on that day (TJ-0925).
- In-kind moves of an option with a contract size other than 100 (a MULT
  line or the row's multiplier) that were valued by an INKIND line's
  per-share price are now valued at the real size. Their deemed gain or
  loss and the plan's cost change; re-run. An INKIND line for an option
  giving both a price and a total that disagree at the real size is now
  refused (named in the problems) (TJ-0933).
- ALLOWLOSS lines with units that are not exactly the sale's (within a
  millionth) now stop the run ('name no single denied superficial loss').
  Write the sale's units as the books carry them (TJ-0921).
- US handoff: a re-described option whose lots differ from the closed
  year's is now a problem (exit 1). Fix the opening's purchase date
  (TJ-0920).
- crypto-sends (TJ-0927): a `--price` saved by an older release has no
  `price_currency` and is still read in the project's current base
  currency. After changing `base_currency` (for example, a copy of a
  Canadian project for a US return), enter those prices again with `tjs
  crypto-sends <acct> --set ID=payment --price P`. Decisions saved from
  now on keep their currency.
- Coinbase (TJ-0981): a crypto-quoted Advanced Trade buy with a fee (Price
  Currency is a coin) gets a cost that includes the fee, and the quote
  coin's proceeds rise by the same amount after `tjs run`. Gains on both
  coins move by the fee's value.
- Kraken (TJ-0991): a ledger swap exported without `amountusd` that has a
  fee in the received coin is valued at the gross units. The spent coin's
  proceeds and the received coin's cost each rise by the fee's value,
  which moves gain between the swap's year and the year of the later sale.
- Coinbase (TJ-0988): a sale with a blank Price whose Total is 0 (the fee
  took the Subtotal) now books its stated 0 proceeds instead of market
  proceeds, so its loss grows. Other blank-Price rows keep their net
  amounts; only the price shown (Subtotal / quantity) and the gross
  change.
- Coinbase (TJ-0992): `tjs run` now stops on a Buy/Sell row with a blank
  Total whose Subtotal does not fit Quantity x Price. Correct the row, or
  fill in its Total, from the Coinbase statement.
- tjs t1135: when foreign cash left one of your accounts in the tax year
  and arrives in another after December 31, re-running can change the cash
  figures. If both accounts are held abroad in one country, the sending
  account's year-end (and maximum) cost rises by that cash's cost. If only
  one of them is held abroad, or they are in two countries, the total now
  reads NOT SETTLED and cash_not_counted names the amount and its cost for
  you to judge (backlog TJ-0946).
- tjs run / tjs checklist: export-coverage may newly show a gap (Warning,
  and attention on the checklist) for a combined account holding two IB
  accounts where one account's statements stop early, or where one .tt
  sale was counted as closing two brokers' positions. Download the missing
  statements, or answer with `tjs checklist --done export-coverage`
  (backlog TJ-0930, TJ-0932).
- Maintainers: scripts/land.sh --no-wait no longer turns on GitHub
  auto-merge. Merge the pull request yourself once its checks pass (the
  message gives the command). With main's rules requiring checks,
  auto-merge is now turned on only after land.sh has seen every check pass
  (backlog TJ-0942).
- TJ-0947: a sale of shares that came from an unknown-cost option's
  exercise or assignment leaves the gain totals and moves to manual
  reporting. Add the option's purchase to get a gain.
- TJ-0948 (taxable spin-off with the fraction paid in cash): dividend
  income rises by the fraction's value, the small capital gain on the
  fraction disappears, and the new shares' cost rises. An RBC .tt hand
  sale of the fraction is still honoured.
- TJ-0949: with two broker accounts' futures in one folder, gains can move
  between years, to the year each account's own position actually closed.
- TJ-0951 (US §355 spin-off): lots bought on or after the record date keep
  their own basis and term, so Form 8949 basis and term can change for
  later sales.
- TJ-0953 (US): a short covered at a loss on the last trading days of
  December and settled in January moves to the next year. A year already
  filed with that loss needs an amendment.
- TJ-0954 (US): an unsized warrant exercise delivered in several rows
  changes the basis of the FIFO lots, and so later sales' gains. The total
  is unchanged.
- TJ-0956 (US): a return of capital that exceeds the basis of many small
  lots raises that year's gain by the missing excess and lowers a later
  sale's gain by the same amount.
- TJ-0990: if you built an opening with `tjs opening ACCOUNT FILE` from a
  holdings file that taxjson-export wrote, run it again with `--force`. A
  Canadian opening's cost changes to the file's base_total_cost.
- TJ-0963: an option position whose contract size is not 100 is now
  skipped by `tjs opening` until ticker.map has its `MULT` line. Add the
  line, then run `tjs opening` again.
- TJ-0960: if an older `--write-missing-history` wrote an oversized
  OPENING cost=unknown line for a pair that also had a broker-marked
  short, edit that line down. The run now sizes it from the long shortage
  only.
- TJ-0957/TJ-0958: `tjs form-export` and the checklist may now say the
  books are incomplete and list sales as NOT in the totals that an earlier
  release counted as covered.
- TJ-0961: US snapshots that earlier releases refused because of a Dec 31
  sale settling in January are now accepted. Re-run `tjs run`.
- TJ-0962: the gains of a year with an option exercised or assigned on or
  before an OPENING snapshot of its shares change when you re-run: the
  premium is now counted once.
- TJ-0964: in projects with two or more taxable accounts, an OPENING
  snapshot plus a rename that only another account reports changes the
  blended gains and holdings on the next run.
- IB, combined statements (combined_broker_accounts = true) and tickers
  traded in two currencies: a purchase that was dropped because another
  account's or currency's Order row covered the same day is booked again
  on a re-run. Gains, ACB and holdings change (TJ-0965).
- IB combined statements with a Ca cancellation: the cancelled fill is now
  the cancelling account's own. A purchase's cost (its commission) and any
  'commission IB kept' FEE row can change on a re-run (TJ-0982).
- IB Flex exports with Settle Date Target: trades take the broker's settle
  date. A sale near December 31 can move to the other tax year on Canada's
  settle-date basis. A statement with a settle date that is unreadable,
  before the trade or more than 31 days after it now stops the parse; fix
  or blank the cell (TJ-0971).
- IB combined statements with a split that is long in one account and
  short in another: the SPLIT ratio is the declared one. Share counts and
  per-share ACB after the split change (TJ-0967).
- IB Flex exports with execution-id columns: alike fills split over two
  statements are both booked. Proceeds, gains and holdings change
  (TJ-0966).
- tjs sanity / tjs opening with an IB statement whose Open Positions are
  Lot rows only now stops with an error. Export the Summary level (the
  default Activity Statement) and use that file (TJ-0969).
- Re-run `tjs run`: a project holding dotted preferred series L or V
  (SYN.PR.L, SYN.PR.V) now books them as separate securities (SYN.PR.L.TO,
  SYN.PR.V.TO) instead of one pool SYN.PR.TO; their gains and ACB move. A
  ticker.map line written for SYN.PR.TO as a workaround may need its new
  spelling. A .tt line that spells such a series with no venue (SYN.PR.V)
  is now kept as written and warned about: write SYN.PR.V.TO.
- Re-run `tjs run`: two generic mappings with different [broker].name and
  the same account number now keep both brokers' identical trades
  (proceeds, ACB and gains rise to include the previously dropped ones).
- Re-run `tjs run`: an income row duplicated across overlapping exports
  can change category (payment in lieu to dividend) when only one copy
  named the Canadian dealer.
- Re-run `tjs run`: an option on a class share with a ticker.map MULT on
  the class root (MULT SYN.B 10) is now sized by it (it was 100 or the
  root's MULT); assignment cost/proceeds and stats move.
- Re-run `tjs run`: a warrant exercise whose share target is renamed by
  ticker.map no longer realizes a loss of the warrants' cost; that cost
  moves into the shares' ACB.
- Re-run `tjs sanity` / `tjs opening` for an RBC Holdings Export holding
  the ticker CASH: the holding now appears (an opening written from such a
  file omitted it).
- A hand-written or edited JSON book whose dividend, interest, withholding
  or fee rows have a date_settle later than their date now converts those
  rows at the paid date's rate (TJ-0974): the converted income amounts
  change. Parser output gives such rows one date, so a project's own run
  is unchanged.
- A .tt DIVIDEND / DIVIDEND_IN_LIEU / TAX line now reads its PRICE column
  (TJ-0984): such a row's per-share amount is no longer 0, and its row id
  changes when PRICE is not 0 (the id now matches a JSON load of the same
  content). A PRICE token that is not a number is now refused with the
  line.
- A .tt file written by an older taxjson-convert-tt from a book with an IB
  trade cancellation booked the cancelled trade (TJ-0985): convert the
  book again, or add `type=trade_cancel` to the end of the cancellation's
  BUYSELL line. The cancelled trade's proceeds and gain then drop out.
- A .tt file converted by an older release from a book that spelled `qty`,
  or that had empty or null times, needs converting again (TJ-0977,
  TJ-0983).
- slip-audit: an interest line that showed 'under-50' can now be 'differs'
  (exit 1, the t5-t3 checklist step not done) when the same broker's T5
  shows other income or its other income brings the total to 50: type box
  13 from the slip.
- slip-audit: a foreign-currency slip's per-box tolerance is now the CAD
  tolerance converted at the year's average rate (smaller for USD), so a
  box that passed before may now differ.
- slip-audit: a slips.toml table with the same box typed twice under two
  spellings ("024" and 24) is now an error: keep one.
- slip-audit --import-cra: a T5 that an older release wrote under a broker
  account that has none of its kind of income, or a T3 placed from an
  equal name-band tie, may be in the wrong broker account: check its
  broker_key. Two equal-figure T5s for two accounts that an older release
  collapsed: import the PDFs again with --write.
- reconcile-slips: a slip CSV row with more cells than its header now
  fails the check until the amount is quoted ("1,000") or written without
  the comma.
- Re-run `tjs run`: after a return of capital that took the ACB / basis
  below the deferred loss it held, the holdings' `deferred_wash` and a
  later sale's `deferred_loss_recovered` in work/ now come out lower (at
  most the ACB left). `tjs stats` / `win-rates` / `winners` / `losers` P/L
  for such sales drops by the amount already consumed. Filed gains and
  taxable amounts do not change (TJ-1017).
- `tjs stats` / `win-rates` figures move in these cases: an assigned put's
  shares sold after a return of capital beyond the ACB (TJ-1006); a
  futures position delivered by an assigned futures option (TJ-1007, lower
  by the premium); a Canadian one-account view next to another account's
  put-delivery short cover (TJ-0994); a spin-off with a same-day return of
  capital of the same amount (TJ-1019). `tjs option-yield` notional and
  yield move for options renamed into a series of another contract size
  (TJ-1003). These are view figures only, never filing ones.
- Canada, `tjs carryover`: when `[carryover] claimed` records less than a
  year's whole loss and the loss rows are in whole cents, the small
  remainder (for example 0.02) is now carried forward and shown as
  available to apply, where an older release showed 0.00. Re-run `tjs
  carryover` before filing (backlog TJ-1018).
- Canada, `tjs estimate` / `tjs plot-tax` / `tjs instalments`: with
  `[[capital_gains_dividends]]` mapping a security that has a dividend and
  a later correction in the year, eligible dividends, the gross-up and the
  estimated tax can go down. They now match a single net payment (backlog
  TJ-1020).
- Scripts that call `taxjson-form-export` directly with gains files from
  more than one year and no `--year` now get exit 2. Pass `--year YEAR` or
  only that year's files. `tjs form-export` is not affected (backlog
  TJ-0993).
- Scripts that call `taxjson-carryover --claimed-year` with a year outside
  1900 to next year now get exit 2 (backlog TJ-1002).
- Canada, grant timing: run `tjs run` after upgrading so each account's
  inventory carries its own share of a pooled written option's recognised
  premium (TJ-1010) and a net-debit write's negative premium (TJ-1012).
  Only harvest --options figures change (planning); booked gains and the
  year's totals do not.
- harvest: when the saved wash-radar reports are from an earlier day,
  harvest now runs the radar live as of today (TJ-1009). Its
  harvestable-now figure for a LOCKED holding can be larger than before,
  as registered-account buys age out of the window.
- Canada, re-run `tjs run`: a broker-marked short covered by a larger buy,
  or an IB sale coded C;O larger than its account's own holding, changes
  gains. The sale of the shares left after such a buy returns to Schedule
  3. A C;O short no longer sells another account's shares, so its gain
  moves to the year it is covered and the other account's ACB and holding
  change. Compare a filed year with `tjs check-filed`.
- Canada, written options: where the same contract is open in two taxable
  accounts and the close is on close timing, or on a pre-since or
  missing-history lot, an assignment's share ACB and a buy-back's gain now
  use the closing account's own average premium. The other account's
  contract keeps its own, so a later close's figure and year can move.
- Canada: work/<account>_gains.json inventory and inventory_year_end can
  now hold a symbol twice, a long row plus short rows carrying `account`
  and `short_pool`, when a short sits beside a long (shares and futures).
  Anything reading those files by symbol should expect it. Gains from this
  display change do not move. The T1135 income of a stock with a marked
  short in another account rises by the compensation left out.
- Canada: a taxable loss whose replacement was bought in a registered
  account and moved to another registered account in parts (out 100, in 60
  and 40) or gathered from two senders into one row is now denied
  permanently: re-run `tjs run`; the denied amount and the gain move
  (TJ-1102).
- Transfer-in coverage: re-run `tjs run`. If a `.tt` sale lies between two
  transfer-ins, or an `INKIND` contribution of a book-value transfer-in
  comes before another transfer-in, `tjs transfers` statuses and the gain
  can move: a transfer-in with no purchase left is booked at its stated
  book value, and one with its own purchase is `.tt_covers` (TJ-1054,
  TJ-1055). Compared with v0.38.0, the second-arrival fix (TJ-0823)
  applies when that purchase is dated after the `.tt` sale; one dated
  before it stays `book_value` unless the purchase line is dated on the
  arrival day.
- A year closed as a single folder, migrated, and with its
  `filed/<year>.json` deleted now shows `lock missing`; check-filed exits
  1 and the checklist's filed-lock step is blocked until the lock is
  restored or `tjs close-year` is run there (TJ-1119).
- `tjs renames` book cost changes for option series written or (US) bought
  at more than one premium; no filed figure moves (TJ-1069).
- An s.86.1 spin-off distributed after the parent was sold: compared with
  v0.38.0, the reduction now moves from the distribution year (a gain with
  proceeds 0) to the year of the sale of the shares it was made on, the
  holding's last sales. An earlier trim's gain does not change. If that
  sale's year is filed, the return needs an adjustment; the run's note
  names the sales (TJ-1026).
- A warrant exercise after a dated RENAME, in an account that held only
  the warrants: the capital loss of the warrants' cost goes away, and that
  cost joins the new shares' ACB, so the shares' later gain falls by it
  (TJ-1132).
- A .tt file written from the books by an older release has no `corp=`
  tokens and keeps booking an s.86.1 reduction as a return of capital.
  Write the file again, or add `corp=<event id> election=rollover_s_86_1
  parent_qty=<parent shares>` to its ADJUST line (TJ-1117).
- RBC, two broker accounts' exports with no Account column in one folder,
  with a merger or spin-off paid partly in cash: re-run. The cash in lieu
  falls to what the broker paid, so the fraction's gain and the cash
  ledger change. Nothing to re-elect.
- RBC, a stock split on a short where the exports mix the layouts with and
  without an Account column, or where an earlier split is under a
  temporary code: re-run. The split's ratio changes, and so do later gains
  and positions.
- Questrade, a parent distributing two securities on the same dates and
  share count: re-run and elect each one with `tjs elect --pending`. They
  have new ids, and an election saved for the merged event no longer
  applies.
- A merger under a taxable election (Canada taxable_disposition, US
  taxable_exchange, reorg_368_boot) whose cash in lieu was paid after the
  exchange: the gain does not change, but the cash ledger's date for that
  cash does, so an FX gain on the currency can move. A .tt CASHBAL between
  the two dates now reconciles.
- Questrade, if you added a RENAME line only because of a false 'looks
  renamed' warning from overlapping downloads: take it out.
- US project with dividend compensation paid on a partly covered short:
  the cover's gain rises and the paid compensation left rises by the same
  amount. Re-run tjs run.
- US project: a cover whose capitalized compensation makes a loss, with a
  re-short within 30 days: the loss is now deferred, so that year's gain
  rises and the replacement short's falls. The 'add it by hand' warning is
  gone: remove any manual adjustment made for it.
- US project: tjs estimate rises by the tax on compensation paid on a
  short that had been netted against a payment received on the same
  security. tjs run first to stamp paid_on_short.
- US project: dil-sum's and dil's payment-in-lieu totals leave out the
  capitalized part, and dil-sum --json adds totals_capitalized (dil
  --json: totals.capitalized_263h).
- US project: readiness may now report compensation-not-settled, which
  makes complete false and makes the checklist's form-export step need
  attention, so close-year refuses without --yes. Add the later rows, or
  use --yes knowing the figure can move.
- Canada and US: a sub-micro position with a real cost sold in parts now
  realizes each sale (Canada's engine: gain rises, the phantom short is
  gone).
- IB, relative to v0.38.0: a CME or Montreal future quoted in an
  Asia-Pacific currency changes date and time on re-run, which can move a
  fill across a year end or a superficial-loss window.
- IB, relative to v0.38.0: overlapping combined statements where one
  account's identical fill was cancelled change gains on re-run; the other
  account's trade comes back and the cancelled one goes.
- fx-cash v2 (--ledger v2): a year where a same-day IB deposit,
  withdrawal, fee or income row shares a day with a timed Forex conversion
  can change on re-run: phantom borrowings and their gains go away.
- taxjson-export --holdings-toml: a holding summed from inputs where not
  all give base_total_cost no longer has base_* fields (it used to show
  one input's figure as the whole holding's). Export the inputs one at a
  time, or pass --base-gains for all of them.
- taxjson-export --holdings-toml: a cost_source = "blended" holding
  another input also holds is now cost_unknown, with no total_cost (it
  used to show a sum of the blended and own-books figures). Export that
  account's snapshot on its own to keep its figure.
- taxjson-export --holdings-toml now exits 2 on a [[holding]] with
  acquired. Use the lot file directly with tjs sanity and tjs opening;
  --report still sums it. A file re-exported by an older release has lost
  its lot dates: go back to the original.
- taxjson-export --holdings-toml now writes cost_currency beside currency
  when the input has it, cost_kind when the inputs agree, and [meta]
  account and broker_account when every input names the same one. A
  consumer that read currency as the cost's currency should read
  cost_currency.
- tjs fetch --positions: run it again after upgrading. A live option not
  in the books yet, on a root with a closed Montreal option, can change
  from .TO / CAD to .US / USD, or lose its currency with a note when
  Questrade's lookup gives no answer.
- Holdings trades arrays: after a split inside a purchase's settle lag, a
  re-run of tjs run can drop entries from a closed round.
- `tjs t1135`: `max_total_cost` can rise for a year with a foreign-cash
  move between two counted accounts of one country, or for a same-day
  round trip at a superficial loss in a foreign-custody account. A move
  with only one end counted now appears in `cash_not_counted` with its
  largest cost: add it by hand if it was held outside Canada.
- `tjs fx-cash --ledger v2`: a year refused because an own move arrived in
  late December and left in early January now computes; `tjs close-year`
  records `early_out` in `filed/<year>.json`.
- `tjs crypto-sends`: a sends.json with same-second sends may have its
  keys moved once (a note names them) and become `schema_version` 2. The
  `crypto_sends.tt` then shows OUT OF DATE until `tjs crypto-sends
  <acct> --write` or `tjs run`. If an export was downloaded again in
  another order before upgrading, check those sends.
- Rates: a Yahoo rate past the fill limit left in
  `~/.currency_price_cache.json` is dropped once when the rates are next
  built. Delete `work/to_base.csv` and run `tjs run` to rebuild at once. A
  row that relied on it may now stop with 'no exchange rate' and needs a
  rate of its own, entered in the base currency as a `.tt` line.
- Generic importer, from v0.38.0: an option closed at price 0 on its
  expiry with no fee column, where the amount is a negative or (on a
  buy-to-close) any commission-sized charge, now books that charge as a
  cost and settles on the expiry day. A Dec-31 expiry's loss moves back
  into the expiry year, and the old +1 'proceeds' becomes -1. Run `tjs
  run` again and compare `tjs sum`.
- Redact: a copy could keep a folder path after a colon or in a file:// URL in a settings
  comment (TJ-1101). Run `tjs redact --force` again before sharing.
- Review figures only; nothing filed changes. Figures that can move after
  upgrading: `tjs stats` and `tjs win-rates` per-class P/L and win/loss
  counts, for two puts sharing one delivery, for an OPENING line dated an
  option split's day (Canada), and for US projects with an OPENING line of
  the stock, a tax_free_355 spin-off of assigned shares, or an earlier
  year's deemed return-of-capital gain.
- `tjs ccd-sum`, `tjs winners` and `tjs losers` CLOSES can move in a
  window that holds a grant-timing write but not its expiry (one fewer) or
  its expiry but not the write (one more, with no premium). A tax-year
  view can list an underlying whose only row is that close, with a gain of
  0.
- `tjs option-yield` of a window can show a larger average notional and a
  lower yield when the series' multiplier is declared on a row after the
  window.
- US spin-off premium: run `tjs run` after upgrading so the cost timeline
  in work/ exists; without one the premium stays on the parent, as before.
- `tjs win-rates 1.5y` and `tjs option-yield 1.5y` now exit 2 instead of
  reporting the tax year.
- `tjs win-rates SYNX` matches SYNX.DE again.
- A US year view, or a Canadian grant-timing year view, can now build
  work/<account>_gains_all.json on demand when the books hold an
  earlier-year return of capital with an assigned option, or an
  earlier-year sold option that can expire in or after the year.
- reconcile-slips, grant timing: re-run `tjs run` so the gains files name
  nil expiries (grant_nil_closes). An option written in an earlier year
  that expired at nil this year then expects a slip row: with none, the
  check now reports MISSING_FROM_SLIP and exits 1, where it was clean
  before. No gain or tax figure changes.
- slip-audit: an amended T3 with no `security` and no [[slip.line]]s no
  longer replaces another T3 of the issuer. If it really amends that
  table, give both the same `security` or comment out the replaced table;
  the audit's notice says so.
- slip-audit: if you applied suggested ROC lines from an earlier release,
  compare `tjs roc-sum` with the T3's box 42. Dated box-42 lines could
  overshoot the slip, a prior year's IB payment could add a prior-year
  ADJUST, and same-day payments could fall short.
- Minimum tax carryover (Canada, with TJ-0719's note): in a year where the
  foreign tax credit takes all of the federal tax, the amount recovered on
  line 40427 falls and the carryover carried forward rises; the tax with
  AMT and carryover does not change. Example shape: a carryover of 5,000
  with years left now recovers only what still lowers tax, and the rest
  stays open. A year already closed with the larger recovery: re-close it
  (`tjs close-year --force`) or enter the carryover from the notice of
  assessment in `[estimate] amt_carryover`.
- `tjs harvest`: the buckets of a VIOLATION with a registered holder can
  move. Only the units a registered account bought in the window of a sale
  today wait; the rest counts as `now`. Planning output only; no filed
  figure changes.
- `tjs wash-radar` and `tjs sell-check`: around a US-only holiday, the
  dates of a renamed TSX listing or a TSX stock with a USD dividend move a
  day later, to the date the engine accepts. Re-run `tjs run` to refresh
  the books.
- `tjs div-estimate`: a payer that changed schedule now forecasts on the
  new one, so its window and next-payment figures move.
- `tjs fees-sum`: %NOTNL moves for a `.tt` option with a `MULT` line.
  TOTAL does not change.
- The checklist's form-export step can move from done to attention on a
  project whose run prints `warning: conservation: ...`. No figure
  changes: run `tjs audit` and check the account's rows for the symbol.
- Canada: a broker sale of .tt units followed by a transfer-in with a
  stated book value is now booked at that value. Figures in such a project
  change on the next `tjs run`: the gain rises (the book value becomes the
  later sale's cost) and the short position goes away. `tjs transfers`
  shows `book_value` instead of `.tt_covers`.
- A project moved by an older `migrate --to-years`, whose filed year holds
  a relative link to a file at the top: repair it with `ln -sfn
  ../../../maps/more.tt 2025/inputs/margin/more.tt` (your own path), then
  `tjs -C 2025 run`. The troubleshooting entry says the same.
- US projects with a §355 spin-off where the broker prints REC and ON n
  SHS: a parent lot bought after the record date keeps its own basis and
  date when the count matches the shares held before the record date. This
  is a change from v0.38.0. When the count matches the pay-date holding,
  or fits neither, every lot still shares it and the v0.38.0 figures stay.
  RBC US projects now get the same check. Run `tjs run` again; a year
  already filed with the older figures may need correcting.
- A US short covered at a loss and delivered in the next year (TJ-0953):
  the gains file gains the key covers_realized_next_year, present only
  when there is one. Nothing else in the file changes.
- A `.tt` file written earlier by `taxjson-convert-tt` holds no cash=:
  write it again from the books so `tjs fx-cash` counts a corporate
  action's cash.
- Canada, close timing, the same written option open in two taxable
  accounts: `tjs list` and `tjs harvest --options` now show each account's
  own premium instead of the average, so the per-account cost and
  unrealized figures move. The total and the filing figures do not move.
- Canada, marked shorts with own moves: compared with v0.38.0 a sale coded
  C;O past the shares an account received matches the control with no
  move. Where the sender keeps shares and sells past them coded C;O, the
  part past its own long now opens a short instead of selling the moved
  shares, under the same note as TJ-1023's filing-figure change.
- Canadian project with a base-cost OPENING on a foreign listing (from
  `tjs opening` on a holdings file): the native books and
  reports/<account>_holdings.toml are back. `total_cost` there is the base
  cost restated at the snapshot day's rate, an estimate of the native
  cost; `base_total_cost` is as stated. Filing figures do not move.
- An option exercised on or before an OPENING snapshot with its shares
  delivered after it: re-run. Against the earlier fix-round build, gains
  on those shares move back to include the premium (v0.38.0 already had
  these figures).
- `tjs find-missing-history` and checklist step 10 can change verdict
  after a re-run: a used-up OPENING cost=unknown line now shows under
  AFFECTS with [!], and old-symbol lines covering a converging rename now
  show COVERED with [x]. Figures do not move.
- IB, combined accounts: a commission refund or a Ca in one account's own
  statement (no Account column) now reaches only that account's row in a
  combined statement. The ACB and gains of such a year change on a re-run.
- IB: a purchase with two alike commission refunds in one statement (same
  date, amount and wording) now has both in its cost, and an overlapping
  copy no longer books it twice. The ACB, later gains and cash change on a
  re-run.
- Canada: re-run `tjs carryover` if you recorded a partial `[carryover]
  claimed` over losses with sub-cent amounts. The carryforward can rise by
  a few cents (0.005 or less per such row) where the old allowance erased
  it. A claim of the filed Schedule 3 total still leaves 0.00.
- Questrade: after upgrading taxjson-fetch, run `tjs fetch --positions`
  again if you hold an option whose series the books show closed. Its
  `.TO` or `.US` suffix and currency in
  `holdings/<account>_live_holdings.toml` can change, with a matching
  change in `tjs sanity`. If the note says the lookup gave no answer, the
  holding has no currency until a later run.
- T1135 with tax_date = "trade": year-end foreign cash cost and
  max_total_cost can change on a re-run when an own move trades in the
  year and settles after it (a double count falls, an omitted amount
  returns). With no arrival in the books, or one end in Canada, a
  previously settled total becomes NOT SETTLED: add the arrival's CASHMOVE
  ... own line, or decide where it was held.
- T1135: max_total_cost can fall when two own departures are in transit at
  the year end, and can flip a filing verdict. A transit between counted
  accounts can become settled when a move next year had named other
  accounts. A move with senders in both countries is now split: the
  counted part is in its row and only the rest is named.
- T1135: a project with a .tt cash line 'its account folder holds several
  books' goes from settled to NOT SETTLED until the line gets at=<book> or
  the file a CASHBOOK line.
- Kraken trades exports: an unpriced coin-to-coin fill with a fee changes
  both legs' value on a re-run, moving gains between the swap's year and
  the later sale's.
- Coinbase: a Buy or Sell row with a blank Total and a Subtotal of 0 that
  does not fit quantity x price now stops the parse; correct it from the
  statement.
- Coinbase with several exports: gains can change where a sale and a rebuy
  shared a compressed second in the repeated hour.
- Export coverage: a combined account can show a new gap that asks for the
  short account's later exports.
- Generic importer: a share buy at a stated $0 with amount = fee stays
  refused, as in v0.38.0: map the row to skip and enter the real cost in a
  .tt file.
- Generic importer: a `MULT` row that v0.38.0 refused can now be accepted
  at the MULT size. A blank fee cell on a $0 option expiry moves that
  expiry's loss back to the expiry year (a Dec-31 expiry: from the next
  year), so compare `tjs sum`.
- Questrade: a chain that holds two securities and a placeholder or
  take-back nothing explains is now UNBOOKED where v0.38.0 merged it into
  one event; book the distributions by hand in a .tt file. Shapes that now
  split into two events get new event ids, so elect them again with `tjs
  elect --pending`.
- Run `tjs run` after upgrading: the fixes to denied-loss tallies,
  same-date US lots and spin-offs read new or corrected engine output.
  Nothing filed changes: gains, ACB and forms are the same.
- Review figures can move in `tjs stats` and `tjs win-rates` (per-trade
  P/L, wins and losses), `tjs option-yield` (avg_notional, annualized) and
  `tjs ccd-sum` / `tjs winners` / `tjs losers` (closes, contracts). This
  applies only to the shapes in the fixes.
- Gains rows can carry two new keys, only in these shapes:
  `deferred_loss_cut` (what a return of capital took of the denied-loss
  tally) and, on a US deemed row, `deemed_lots`.
- A year view can now build `work/<account>_gains_all.json` on demand in
  two more cases: a US project with an assigned option in any taxable
  account and a return of capital in another, and a Canadian pool that
  went short before the year with an option assigned before it. The first
  such view takes a little longer.
- tjs slip-audit --import-cra: a T5 with income no broker account holds,
  where the broker's second account has trades only, used to be written
  under the paid account and is now listed. A table an older release wrote
  that way: check its broker_key's account.
- tjs slip-audit: a T3 naming one listing beside another listing of the
  same root no longer shows false differences on Canadian dividends and
  foreign income. No computed tax figure moves.
- tjs reconcile-slips: a row with an amount of 000 or 050 right after a
  whole number now fails the check until the amount is quoted, as a row
  with surplus cells already does.
- Re-run `tjs run` after upgrading: `tjs harvest` figures move. A
  registered long call's part of an open VIOLATION's loss leaves 'now'
  until the call's buy ages out, which needs the radar's new
  registered_window_last_add field in the saved reports; with several
  taxable accounts, 'now' drops because registered units apply to each
  account's row.
- `tjs harvest` can now stop with exit 2 ('no sheltered_base.json in work/
  ...') when the saved wash-radar reports are of an earlier day or older
  than the books and that file is missing in a project with a registered
  account: run `tjs run` first.
- `tjs wash-radar` / `tjs sell-check`: a US listing renamed into a TSX
  listing with no trade of its own moves its safe-sale date a day later,
  to the date the engine agrees with. `tjs buy-check` of an option
  spelling a same-market share line rewrites can now answer UNSAFE where
  it said SAFE.
- US projects: run `tjs run` again if a negative payment in lieu is dated
  within 31 days after a short's cover, with no short open on the pay
  date. On a short closed within 45 days in the same year, the cover's
  gain falls by the payment (Form 8949 cost rises) and the payment leaves
  `tjs sum`'s payment-in-lieu figure. On any such row the estimate no
  longer subtracts it, so it can rise when the security also received a
  payment. Check the new note "is read as paid on that short": the rows
  carry no ex-date, so this is a reading of the dates, and a charge that
  actually reverses a smaller payment you received leaves the estimate
  high by the tax on it.
- US, Questrade §355 spin-off with the same ON n SHS in two broker
  accounts of one folder (combined_broker_accounts): re-run `tjs run`.
  Figures can move when a lot was bought on or after the record date. A
  later purchase that came with a due bill now gives up its share of
  basis, and its spun-off shares take that lot's date. Your saved election
  stays.

### v0.38.0

- **A redacted copy left in inputs/ is no longer read.** An account
  folder holding a `NAME.redacted.csv` (or `.tt`) that `tjs redact FILE`
  wrote beside its export had those rows booked twice. Run `tjs run`:
  that account's gains, income and holdings drop to their true figures;
  if a return used them, compare. Move the copy out of inputs/ (`tjs
  redact --out DIR FILE` writes it elsewhere).
- **Moves between your own accounts and in-kind moves can change gains
  and costs.** Run `tjs run`, then compare a year already filed (`tjs
  check-filed`):
  - Canada: a merger whose ratio differs by account, after a move of
    your own between two taxable accounts: the share count after the
    merger, the gain on a later sale and the year-end holdings change,
    because they were wrong before.
  - Both countries: where a taxable account's transfer-out is an in-kind
    move to a registered account that the run did not book, and another
    taxable account has a transfer-in of a different quantity of the
    same security within 10 days, that transfer-in is now booked as one
    from outside your books (at its stated book value, else said as
    ATTENTION), not as a move of your own. In Canada the pool's cost
    takes in the stated book value; in the US the receiver's lots carry
    the stated basis, not the sender's. Settle the in-kind move as its
    warning says; the transfer-in's figure no longer changes when you
    do.
  - A taxable leg and a registered leg 11 to 45 days apart are now an
    in-kind move "NOT booked", a warning naming its INKIND line (`tjs
    run --strict` stops). Add that line to book the contribution or
    withdrawal; the contribution's sale or the withdrawal's purchase
    then enters the figures. An unbooked in-kind withdrawal's taxable
    leg is no longer a NO-cost arrival: delete any .tt BUYSELL or
    OPENING added on the old "NO cost" or "missing purchase" advice and
    add the INKIND line instead.
  - US: where a transfer-out had two candidate transfer-ins in your
    other taxable accounts within 10 days, the lots now go to the
    closest-date receiver and the other arrival is booked at its stated
    basis. A pairing that takes part of a row (100 out, 90 in) now
    carries the paired units' lots, so sales that read as a short are in
    the totals, and the run says ATTENTION ... the quantities do not
    pair (`--strict` stops). Moves whose legs differ only by ticker.map
    spelling, or that were delivered in parts, carry lots too.
  - A transfer journal between two listings the run joins (RBC US-dollar
    units, an IB to Questrade listing change) is now a move of your own:
    the per-account books (`<account>.sum`, `tjs list`, `tjs sanity`)
    move the units between the accounts. Canada's pooled filing figures
    do not change; in a US project the lots carry across, so a figure
    there can. Delete any .tt purchase added on the old NO-cost advice.
  - Canada: coins moved between two taxable crypto accounts now show in
    the receiving account's views (`tjs list`, find-missing-history,
    `reports/<account>_holdings.toml`); no filed figure changes. Delete
    any OPENING cost=unknown line written for such a sale.
- **Crypto income and cost can change on a re-run.** Run `tjs run` in a
  project with a Coinbase or Kraken account:
  - Kraken: a reward paid in CAD or EUR whose fee was charged in another
    currency or a coin changes its income (it was the USD net labelled
    as that currency). US projects: a stablecoin reward whose fee was
    paid in another currency now costs its full par value, which lowers
    a later gain on those coins.
  - Coinbase: a reward with no Subtotal and no Price is income at its
    Total less the fee, so the staking income and the coins' cost go
    down by that fee. A Convert with no Subtotal is valued at its Total
    less the fee, with the fee added to the coins received: the proceeds
    of the coins given up and the cost of the coins received both move.
  - A code ticker.map folds into a USD stablecoin with a `GLOBAL` line
    is now US-dollar cash on Coinbase: the stablecoin position goes
    away, and `tjs fx-cash` and the `tjs crypto-sends` pool include it.
  - A Kraken instant trade split across two yearly ledger exports is now
    booked, including one whose receipts (or spends) are themselves split
    between the two: its disposition and acquisition appear, with every
    leg, and the UNBOOKED warnings go. If you entered it by hand in a .tt file, remove that
    entry.
  - `tjs crypto-sends` no longer books a network-fee sale for a send
    that arrived as two deposits in one account: delete the `-fee` line
    an older release wrote to crypto_sends.tt for such a send, and run
    again. Two exports' Send or Receive rows alike but for their ID now
    count as two moves, so crypto-sends can list a send it did not list
    before, which then needs a decision.
  - Rows that were booked now stop the run, naming the line. Coinbase: a
    reward with a negative quantity, Subtotal or Total (remove it from
    the export and enter the correction as .tt lines); a Convert or
    reward whose Total, Subtotal and fee do not add up, or whose fee is
    not less than its Total, and a Convert that charges a fee with
    Subtotal, Total and Price blank (fix the row or download it again).
    Both: two downloads that give one custody row id (a Kraken
    withdrawal or deposit, a Coinbase Send) or one Coinbase reward with
    different content: keep the newer download only, or correct the row.
- **Income and cost read from broker files can change.** Run `tjs run`:
  - Questrade and RBC Direct: a reinvestment reversal now cancels only a
    reinvestment of its own broker account and, at Questrade, its own
    currency. Where one was matched across currencies or accounts, the
    ACB and income change. A reversal with no original of its own
    account and currency is refused: add the missing older export.
  - Questrade: a reinvestment, stock dividend or cash in lieu that a
    later row reverses now drops out of both overlapping downloads even
    when they write its numbers differently (10 and -100 in one, 10.0000
    and -100.00 in the other). One copy stayed booked as phantom units,
    so the ACB of that security and later gains on it change.
  - IB: a dividend or return of capital named by ISIN may move back to
    the listing actually held on its date when the statement has a split
    or ticker change of the other listing; the ACB follows.
  - Webull: one account's downloads pasted into one file can change that
    account's gains, as a day's sale and rebuy now replay in the order
    each download lists them.
  - Generic importer: a key of `[actions]` written with surrounding
    spaces now matches rows, so rows it left unmapped (an UNBOOKED
    warning) are booked.
  - `tjs slip-audit`, a typed T3 with return of capital: if you sold
    units of the fund between its distributions and already pasted the
    older single `ADJUST ... type=roc` line on the last distribution,
    replace it with the new lines (or the fund's own per-distribution
    breakdown). The units sold get a lower ACB, so their gain rises.
  - After a rename-only SPLIT (ratio 0), the new ticker's record-date
    holdings include the renamed shares, so a distribution sized on them
    can change.
- **Canada: a TSX-listed security traded in US dollars can settle a day
  later.** A trade in US dollars on a Canadian market (a fund's
  US-dollar unit, such as QZX.U.TO) whose export prints no settlement
  date (always for IB; for Questrade, RBC or a generic import only when
  the settle cell is blank) now settles on the next day both Canadian
  and US clearing settle, as CDS settles US dollars (tax-logic
  CA-DATE-05). Before, a trade made the day before a US-only holiday
  (Martin Luther King Jr. Day, Memorial Day, Juneteenth, the Fourth of
  July or the Friday it is observed, US Thanksgiving), or on it, settled
  on that holiday. Run `tjs run`: such a trade's cost or proceeds is
  converted at the new day's rate, so its ACB and gain can change, and a
  sale in the last trading days of December can move into the next tax
  year. Canadian-dollar trades and printed settle dates do not change.
- **A `.tt` file written or copied by an older release may need a line
  changed.** Then run `tjs check-tt` and `tjs run`:
  - A warrant or right exercise (from `taxjson-convert-tt`, or copied
    from `tjs events`): write the file again, or add
    `exercise_of=SHARES` to the end of the warrant's ASSIGN line. The
    exercise year's capital loss of the warrants' cost goes away, and
    the shares' cost, and so a later sale's gain, carries it.
  - Dividend, payment-in-lieu, tax or ADJUST lines copied from `tjs
    events`, `divs`, `dil` or `roc`: copy them again, or add `record=`,
    `label=`, `dealer=`, `issuer=` and `type=` by hand. A January trust
    distribution with a December record date moves back to the record
    year, a Canadian dealer's payment in lieu is a deemed dividend
    again, and a `type=roc` ADJUST is return of capital again.
  - An opening balance copied as `BUYSELL DATE 00:00:00 ...`: replace it
    with its `OPENING DATE SYMBOL QTY CUR TOTAL [LOT-DATE]` line (or
    copy it again), which corrects a doubled position or a missing lot
    date.
  - A stock dividend's shares: write the file again, or add
    `type=stock_dividend` to the end of that BUYSELL line. A US sale of
    the old shares then gets its share of their basis.
  - A purchases.tt drafted from IB lots by `tjs find-missing-history
    --write-purchases` in a `tax_date = "settle"` project (Canada's
    default) holds the trade date: change each line's date to the
    settlement date (T+2 before late May 2024, T+1 after, market
    holidays skipped), or draft it again with `--write-purchases
    --force`. A foreign-currency lot's ACB moves by the rate difference
    between the two days, and the superficial-loss window moves with the
    date.
  - A line that gives the same `key=` token twice now stops `tjs run`
    (`tjs check-tt` names it): delete the one you do not mean. If the
    second value was the one you meant, the figures change from what the
    first gave.
  - A purchases draft kept from `tjs find-missing-history ACCOUNT
    --write-purchases` may name a transfer-in's source wrongly, or leave
    out a line the run needs: draft it again with `--write-purchases
    --force`.
- **`tjs t1135` can change: compare it with a T1135 already filed.**
  - The cash an account holds outside Canada now counts toward the
    $100,000 test, a category 1 row at its cost: a crypto account's US
    dollars and USD stablecoins, and the cash of an account whose
    `custodian_country` is outside Canada. A project below the threshold
    before may now need a T1135: run `tjs t1135` again. The cash is read
    on the project's tax_date dates, and its INCOME (and its country's)
    includes the interest credited on it, converted to CAD. A USD
    stablecoin reward is that cash row's income, no longer a `CRYPTO 6`
    row of its own.
  - If `tjs fx-cash --ledger v2` refuses (usually a missing `CASHOPEN
    <Jan 1> USD <units> <cost>` line, `0 0` when none was held), the
    verdict reads NOT SETTLED and the checklist's t1135 step needs
    attention: fix what the ledger names and run `tjs t1135` again. A
    crypto platform's cash shows under country CRYPTO until you set
    `custodian_country` on the account (`"CAN"`: not foreign property).
  - An account held with a custodian outside Canada (a US brokerage
    account): set `custodian_country = "USA"` (ISO alpha-3) under its
    `[accounts.NAME]` table and run `tjs t1135` again. Its Canadian
    issuers' shares become category 6 rows under that country, at the
    account's share of the pooled ACB (its units that day times the
    pool's cost per unit), which can raise the maximum total cost and
    change the filing verdict. Nothing changes while the key is unset.
    In a Canadian project `tjs format`'s per-account reference block now
    lists the key, so a taxjson.toml formatted by an older release shows
    that block as changed until `tjs format` runs again.
  - The cost amounts are now the engine's (`tjs run`'s) pools: they can
    rise for a warrant exercise or an exercised call with a same-day
    sale, and differ for a split inside a trade's settlement lag. A
    foreign futures contract reopened within 30 days of a loss carries
    the denied loss as its cost amount, a row of its own. Either can
    raise the maximum total cost near the $100,000 threshold.
  - INCOME can rise: a dividend paid on Dec 31 that settles in January
    counts in its pay year, and interest rows that name a held foreign
    security (a bond's coupon) are added to that property.
  - A new warning and `! ` line name shares on a Canadian listing whose
    ISIN is foreign. Once you have checked, add `T1135 SYMBOL COUNTRY`
    (or `T1135 SYMBOL CA`) to ticker.map; with the country line their
    cost counts toward the threshold.
  - `--year-wash-only` is ignored, with a note; in `--json`,
    `deferred_wash_not_in_cost` is always `{}` and `full_history_wash`
    always true.
  - `tjs t1135 --json` adds `total_settled`, `cash_accounts`,
    `cash_ledger_status`, `cash_not_counted` and `cash_unknown_cost`,
    and cash rows carry `cash`, `cash_account`, `currency` and
    `cash_why`; existing keys are unchanged. Canada's gains, ACB and
    income figures do not move.
- **Currency gains in crypto-sends and fx-cash can change.** Run `tjs
  run`, then `tjs crypto-sends` and `tjs fx-cash`:
  - crypto-sends (Canada): the US-dollar and stablecoin pool includes a
    Coinbase account's US dollars, so a stablecoin send's currency gain
    and `pool.avg_cost` / `units_now` change for anyone who held USD on
    Coinbase; a coin bought in USD by card or bank, with no USD deposit
    row, now draws on the pool and may show "the USD/stablecoin pool
    went short". A send that drew on a Kraken stablecoin reward whose
    fee was in CAD gets a much lower currency gain. Sends decided self
    (and Kraken Hybrid Earn moves) stay in the pool, so the gains of
    later gifts and payments, and `units_now`, change.
  - With `fx_cash_ledger = "v2"`, a stablecoin gift or payment's
    currency gain belongs to `tjs fx-cash`: put the `fx-cash v2:
    CASHMOVE <date> USD -<units> proceeds=<value>` line crypto-sends
    shows (or `kept` for a self send) in a .tt of the account, and do
    not add crypto-sends' total by hand. If you added it to a v2 figure
    on an older release, take it out. With the default ledger (v1)
    nothing changes: add it by hand. The two figures can differ: v2
    prices against all taxable accounts' US dollars and does not apply
    the superficial-loss rule.
  - Ledger v2: a conversion's commission in the base currency is part of
    its cost (buying foreign currency) or comes off its proceeds
    (selling it), so gains on currency bought from CAD drop by those
    commissions; a v2 figure filed before the upgrade was too high by
    them. A commission charged in the currency sold or bought (a Kraken
    fee in USD on US dollars sold for CAD) is now part of the conversion
    too, not a spend with a gain of its own: for a year with one, run
    `tjs fx-cash --ledger v2` again; the gain moves by about the fee
    times the day's rate less its cost. In a US project, a
    USD-stablecoin reward priced in EUR or another foreign currency no
    longer adds that currency to the pool.
  - Both ledgers: securities moved in kind into or out of a registered
    plan, and transfers arriving at book value, no longer move cash, so
    the figures change, and ledger v2 may now compute where it said NOT
    COMPUTED. An opening balance in a foreign currency (a .tt `OPENING`
    line) no longer takes cash out of the account either: a ledger that
    showed an overdraft or an unreconciled balance on the snapshot day
    may now reconcile, and its figure may change. Ledger v1:
    USD-stablecoin rewards priced in CAD are now taken in as US dollars,
    which changes the USD pool and its ACB.
  - A work/to_base.csv whose rates are to another currency than
    `base_currency` (copied from another project, or older than a base
    change), or that mixes targets, now stops crypto-sends and the
    de-peg rates: delete it and run `tjs run`.
- **Canada: the estimate's foreign tax credit follows forms T2209 and
  T2036.** Run `tjs estimate`, `tjs amt`, `tjs plot-tax` and `tjs
  instalments` again. If the withholding on your foreign dividends is
  more than the federal tax on their share of net income (with 15%
  withheld, a taxable income under about 105,000 in 2025), the federal
  credit drops to basic federal tax x foreign dividends / (net income
  less line 25300); the provincial credit takes the rest, up to the
  province's tax otherwise payable x the same share (Ontario and Alberta
  before their dividend tax credit), and anything beyond that is not
  credited. So the estimate, the instalments built on it and the AMT
  check rise. The provincial share now divides by net income less line
  25300 (it used line 23600). In `--json`, `trace_with.fed_ftc` is now
  the federal credit claimed (it was the foreign tax), with
  `foreign_tax`, `ftc_share`, `fed_ftc_limit` and `prov_ftc_limit`
  beside it; new top-level keys `foreign_tax_creditable`, `ftc_federal`
  and `ftc_provincial`; `ftc_assumed` keeps its value.
- **Canada: the minimum tax's foreign tax credit is s.127.54's, and a
  spin-off's deemed dividend takes no assumed withholding.** In a year
  with foreign dividends where AMT binds, `tjs amt` and `tjs estimate`
  show a higher federal minimum tax, provincial AMT and minimum tax
  carryover. A taxable spin-off's deemed dividend of a foreign issuer,
  in an account whose books carry no TAX row, no longer takes 15%
  assumed withholding: the foreign tax credits fall, and the estimate,
  the instalments and, where AMT binds, the minimum tax and its
  carryover rise, by up to 15% of the deemed dividend. A year closed by
  an older release recorded the lower carryover in `filed/<year>.json`
  (`carryforwards.minimum_tax`), which the next year reads: if AMT bound
  that year with foreign dividends or such a spin-off, close it again
  (`tjs close-year --force`) or enter the carryover from the notice of
  assessment in `[estimate] amt_carryover`. If a broker did withhold on
  the spin-off, add a .tt TAX line. In `--json`, `amt.ftc` is the
  special credit, with `ftc_regular`, `ftc_foreign_taxes` and
  `ftc_income_limit` beside it; `ftc_source` for a mix of TAX rows and
  the assumption starts "TAX rows X + Y assumed" (it said "actual TAX
  rows"); new keys `ftc_basis`, `foreign_tax_from_rows`,
  `foreign_tax_by_assumption` and `foreign_div_noncash`.
- **Canada: the tax on investment income with AMT can drop.** When your
  other income alone owes minimum tax (other income with large
  `carrying_charges` or `deductions`), that top-up is no longer counted
  against the investments: `estimated_tax_with_amt` in `tjs estimate
  --json`, `tjs amt`'s "with AMT and carryover" and `tjs plot-tax`'s
  "With the minimum tax" drop by it. The return's own minimum tax, the
  carryover `tjs close-year` records and the instalments do not move.
  New `--json` keys `amt.base_topup` and `amt.topup_attributed`. The AMT
  CHECK's text changed ("=> TOTAL WITH AMT" is "=> ESTIMATED TAX ON
  INVESTMENT INCOME WITH AMT:", "=> AFTER CARRYOVER" is "... WITH AMT
  AND CARRYOVER:", and the "federal / ON" row is two rows): a script
  that scrapes it should read `--json`.
- **Canada: the foreign tax credit counts each security's withholding
  only up to 15% of that security's own foreign dividends** (ITA
  s.126(7), s.20(11); form T2209), not 15% of all foreign dividends
  together. A security is summed across the taxable accounts that hold
  it. Where one security had more than 15% withheld (a 30% US
  withholding with no treaty form on file) beside a security with less,
  or a spin-off's deemed dividend was in the year, the credit falls and
  the estimated tax rises, by at most the withholding above each
  security's 15%. Run `tjs estimate`, `tjs amt` and `tjs plot-tax`
  again:
  - The --details note names the amount above 15% by security, as
    possibly deductible on line 23200; the estimate does not deduct it
    (a deduction you claim goes in `[estimate] deductions`). The broker
    rounds each 15% up to the cent, so a security can show a cent above
    the limit.
  - A TAX row with no symbol, or whose symbol paid no foreign dividend
    in the year, counts only up to 15% of its account's foreign cash
    dividends that no TAX row names; a note says how much counted.
  - In a year the minimum tax applies, the special foreign tax credit
    can fall with it, and the AMT top-up and the carryover it creates
    can rise: a year already closed keeps what its lock recorded (close
    it again with `tjs close-year --force`).
  - `--json` adds `foreign_withholding_over_cap_by_security` and
    `foreign_withholding_unpaired`; `ftc_source` reads "capped at 15% of
    each security's foreign divs".
- **Canada: in a year the minimum tax applies with foreign tax withheld,
  the minimum tax carryover the year creates and the provincial minimum
  tax change.** Both move only where AMT binds and the special foreign
  tax credit is above the regular federal credit (foreign dividends with
  tax withheld and little regular tax); without foreign tax nothing
  moves. Run `tjs estimate`, `tjs amt` and `tjs instalments` again:
  - The carryover a year creates is now its s.120.2(3) additional tax
    (T691 Part 7 line 14), higher than before by a third of the special
    credit above the regular one: in `tjs amt`'s "Created this year
    (additional tax)", the carryover `tjs estimate` carries forward, and
    what `tjs close-year` records in `filed/<year>.json`
    (`carryforwards.minimum_tax`: `created`, `closing_by_year`,
    `closing`). The year's tax does not change. A year closed by an
    older release keeps the lower figure in its lock, and the next year
    reads it: if AMT bound that year with foreign tax, compare the
    lock's `created` with line 14 of Part 7 of the T691 you filed, then
    close that year again (`tjs close-year --force`) or enter the
    carryover from your notice of assessment in the next project's
    `[estimate] amt_carryover`. In `--json`, `amt.carryforward` and
    `amt.carryover.created` are now that figure (`amt.excess_fed` stays
    the excess), with the new key `amt.additional_tax_sftc_part`.
  - The provincial side follows forms T2036, AB428 and BC428: Alberta's
    minimum tax rises (35% of the minimum amount over basic federal
    tax), as does British Columbia's (its factor of the s.120.2(3)
    additional tax), and Ontario and Alberta may now take a provincial
    foreign tax credit against the minimum tax. So the AMT top-up, the
    tax on investment income with AMT and the instalments' net tax owing
    move; the federal minimum tax does not. `tjs amt --json` adds
    `provincial_ftc_regular`, `provincial_ftc_min_tax`,
    `provincial_ftc_change`, `provincial_amt_base`,
    `provincial_amt_base_kind`, `minimum_amount`, `basic_fed` and
    `additional_tax_s120_2`.
- **Year end and filed years:**
  - `tjs check-filed` (and the drift check in `tjs run`) in a filed year
    whose inputs were frozen from a shared folder may print new notes: a
    shared UTF-16 export with a changed row of the year, a shared generic
    mapping (`<csv>.toml`, `generic.toml`) changed since the close, or a
    shared file it could not compare. `tjs years` may newly mark such a
    year `shared changed` or `shared unchecked`. No figure moves: each
    is a correction in the shared folder that the filed return does not
    have. Compare it with the year's own copy, then amend (copy it in,
    `tjs run`, file the T1-ADJ, `tjs close-year --force`) or keep the
    books as filed.
  - A next year whose `prior_year_record` names a lock from an older
    release with filed dispositions dated outside that lock's year now
    stops in estimate, amt, carryover and handoff. Close that year again
    in its project with `tjs close-year --force --filed-dispositions
    <CSV>`, the CSV holding only that year's sales.
  - A closed year whose lock was deleted (its taxjson.toml still carries
    the freeze note) now stops the next year's estimate, amt, carryover,
    handoff and `fx-cash --ledger v2`: restore filed/<year>.json from
    git or a backup, or close the year again.
  - A closed year with a loss sale sharing its date and time with a
    replacement bought before it: run `tjs close-year --force` for that
    year to rewrite the record's ACB and deferred figures.
  - `tjs carryover` shows less available to apply where a year has its
    own `[carryover] claimed` entry, and in a closed year shows the
    lock's APPLIED and carried balance instead of the books' rebuild, so
    the balance after the year can drop to what close-year carried
    forward.
  - A filed year built on an earlier year's net capital loss that has
    since been closed again with another balance now warns in
    check-filed and the run, and `tjs run --strict` stops. If its return
    applied more than the new balance, it needs a T1-ADJ and a `tjs
    close-year --force` there. A first year closed with no `[estimate]
    other_losses` may get a note giving the net capital loss the books
    carry in: if that loss is yours, set `other_losses` and close again
    (after filing).
  - `tjs years` may newly mark a filed year `shared changed`, and
    check-filed and the run name a shared export that gained rows of
    that year (or a new shared file holding them), a removed duplicate
    row, or a Webull or RBC-dated row that went unjudged before. Compare
    each with its copy in inputs/ (`tjs -C <year> check-filed`); amend
    only if the filed return was missing the row.
  - A year migrated by an older release's `migrate` still shows its
    taxjson.toml as a changed frozen input, because the lock has no
    migrate record: check the edit, then `tjs close-year --force` there
    to record the current file, or leave it. The checklist's filed-lock
    step is now attention for a frozen year whose `[settings]` names
    `inputs_dir` or `tobase_map` again: delete that line, then `tjs
    run`.
  - `tjs handoff` may newly exit 1 on a Dec 30-31 row the broker
    corrected after the close (compare it with the slip and amend for
    the difference it reports), and exits 1 against a record that is not
    the year before the project's (close the year before in its project
    and hand off against that record).
  - Canada: a project on `option_premium_timing = "close"` whose prior
    year's lock records grant timing, or reports a written option's
    premium, gets an ATTENTION row from `tjs option-boundary`, and so
    from the checklist's option-boundary step: set
    `option_premium_timing = "grant"` with `option_grant_timing_since` =
    that year, or amend that year to remove the premium.
  - A `prev` snapshot an older release kept after a `run --account` is
    not marked partial: run fully twice to get a clean `prev`. `tjs
    compare filed` against reports an older release kept shows one
    fees.rpt change once (the "not from a broker export" line for
    checklist_results.json); nothing to do.
  - A year closed as a single-folder project and then migrated (`migrate
    --to-years`): `tjs check-filed` or `tjs years` may now name a shared
    export or decision in ../inputs that changed since its close. No
    figure moves: compare it with the year's copy, then amend or keep
    the books as filed.
- **US: figures that can change.** Run `tjs run`, then `tjs check-filed`
  in a closed year; a drift is reviewed, then amended or the lock
  refreshed with `tjs close-year --force`:
  - `tjs estimate` (and `tjs plot-tax`) falls where a long-term gain or
    qualified dividend lies between the end of the 0% capital-gain band
    and the end of the 12% ordinary band (taxable income of 48,350 to
    48,475 in 2025, 49,450 to 50,400 in 2026), by up to 3% of the part
    in that range.
  - A `[carryover] claimed` entry for the project's own year is now the
    deduction the estimate's carryover after the year and the close-year
    lock count. A lock an older release closed with a claimed entry, or
    with no `[estimate] other_income`, may carry too much: set the
    year's claimed entry (the Schedule D line 21 deduction) and close
    the year again with `tjs close-year --force`. The next year's `tjs
    handoff` flags a claimed entry that differs from the lock's
    deduction.
  - A US lock now records each lot held at Dec 31; one closed by an
    older release has none, and `tjs handoff` checks it by position only
    and says so: close that year again to have its lots checked. An
    opening whose lots differ from the record's makes handoff exit 1
    even when the units and total basis match.
  - Part of a wash-sale replacement lot moved to another of your taxable
    accounts (or journaled to another listing): the basis add and
    holding period split between the parts, so the gain and term of a
    later sale of either part change.
  - A loss on shares sold after a stock dividend, with purchases in the
    window the dividend was paid on, can be disallowed on more shares,
    and the replacement lots' basis changes with it. A sale of entitled
    shares between a stock dividend's ex or record date and its pay date
    has a lower cost, and the new shares carry that basis with the sold
    shares' dates; for a sale in an earlier year or a wash sale the run
    prints an ATTENTION line: move the amount by hand with .tt ADJUST
    rows.
  - A washed loss on a broad-based index option (SPX, XSP, NDX, RUT, VIX
    roots) is now allowed, and the replacement contract's cost falls by
    it; Form 6781's list shows the realized P/L.
  - In a year after a filed year closed with the next January's rows,
    the "wash-sale basis add to the ... sale (filed ...)" row and its
    ATTENTION line go away, and that year's loss is smaller by the add:
    run both years, and correct a return that already has the extra row.
  - Form 8949: a re-short's (d) proceeds and (e) cost both rise by the
    wash-sale loss it carries; (h) and the year's gain do not change.
    The TXF and `sum`'s Part totals change the same way, and a year
    closed on an older release reports drift on the Part I/II proceeds
    and cost lines (the gain lines match).
  - `tjs edge-cases`' "Denied losses carried in positions held at the
    end of <year>" can change in a project on `tax_date = "settle"`
    (Canada too on `"trade"`): a trade on Dec 31 that settles in January
    counts on the project's own dates. No filed figure changes.
- **US: the year's §1256 P/L is split 40% short-term and 60% long-term,
  as Form 6781 splits it.** In a project with futures, options on
  futures or broad-based index options (SPX, NDX, ...), run `tjs run`,
  then `tjs estimate`, `tjs carryover` and `tjs plot-tax`:
  - The estimate on a §1256 gain goes down, because 60% is taxed at the
    long-term rates. NET ST / NET LT and the short- and long-term
    carryover move between the terms; the total carryover does not
    change.
  - A US year already closed with §1256 P/L that carried a loss out: its
    lock carries that P/L all short-term. The next project's `tjs
    carryover` shows "! YEAR: its lock carries ... of §1256 P/L all
    short-term (closed before the 60/40 split)", and the estimate notes
    it. Close that year again with `tjs close-year --force` in its
    project, then check `tjs handoff` in the next project. A lock that
    carried no loss out needs nothing.
  - `--json`: the close-year lock's `carryforwards.capital_loss` records
    `section_1256_gain` (the year's §1256 net) and its parts
    `section_1256_short_term` and `section_1256_long_term`. `tjs
    carryover --json` rows have `section_1256` whenever the year has
    §1256 P/L (before: only with a carryover), its two parts, and
    `section_1256_unsplit` for a lock closed before the split. `tjs
    estimate --json` (US) adds `lt_input`, `section_1256_short_term` and
    `section_1256_long_term`, and `st_input` holds the §1256 short-term
    part, not the whole §1256 net.
- **Inputs that are now refused or read differently:**
  - Shared layout: a spreadsheet in `../inputs/<account>/` stops `tjs
    run` (exit 1) until its CSV conversion sits beside it or it is moved
    out. A subfolder of exports there gets a warning: move its files up
    a level so they are read. That can change a year's figures, because
    those trades were left out.
  - holdings/: a broker positions CSV saved there (an RBC Holdings
    Export, or an IB Activity Statement with Open Positions) is now
    compared by `tjs sanity` and the run's holdings check, so
    differences it skipped can appear. Any other file there makes sanity
    INCOMPLETE until it is moved out or saved as a holdings TOML or
    broker report. An RBC or IB positions file with a row that has a
    quantity and no symbol, a column given twice, or an IB contract size
    of 0 or below is refused; an RBC cost column whose label names a
    currency in lower case or in brackets is read in that currency.
  - `tjs sanity`: a group with a dated holdings file and an undated one,
    where the books changed after the dated file and a file has no
    `[meta] broker_account`, is refused (exit 2); it was compared clean.
    Add `broker_account` to each file's `[meta]`, give the undated file
    an `as_of`, or check one file at a time (`tjs sanity margin=FILE`).
  - `tjs run` stops on a parsed row with an impossible date or a NaN or
    infinite number, naming the file and line, and on an option with an
    impossible expiry or a strike that cannot be written to the 0.001:
    book such a contract in a .tt file under a symbol of your choice.
  - Webull: a file holding two accounts' downloads stops the run: save
    each account's download as its own file, in the folder of the
    taxjson.toml account it belongs to.
  - Generic importer: a mapping with two `[actions]` keys that differ
    only in case or spaces and map to different actions stops the run:
    keep the right line.
  - Questrade: a folder whose exports (in separate files) hold a
    registered plan and a taxable account is refused: move each plan's
    exports into its own inputs/<account>/ folder with the right type.
    Two taxable Questrade accounts in separate files of one folder, or a
    lone export whose Account Type contradicts the folder's type, get an
    ATTENTION line: set `combined_broker_accounts = true` for the
    account if they are meant to be combined, or move the export.
  - Questrade, a US project: a TFSA, RESP, RDSP or FHSA export in a
    `type = "taxable"` account is now booked (beside a margin account's
    exports only with `combined_broker_accounts = true`; such a folder
    was refused). In a `type = "sheltered"` account it gets an ATTENTION
    line (a US return taxes the plan, tax-logic US-BASIS-09), and `tjs
    run --strict` stops until it moves to a taxable account's folder.
    Moving it puts its trades on the return, so the US figures change.
  - `tjs fetch --positions` (Questrade) stops on a malformed positions
    response instead of writing an empty snapshot. A live option's cost
    in holdings/<account>_live_holdings.toml uses the books' contract
    size, so `tjs sanity`'s cost comparison for mini contracts changes;
    an option the books do not hold yet takes the contract size
    Questrade states (a mini contract 10 shares, not 100), and a
    contract adjusted by a corporate action (a root such as SYN1 on SYN)
    is written with `contract_multiplier_unknown = true`, its cost
    unknown until `tjs run` has its trade in the books: run `tjs
    fetch --positions` again for a snapshot that holds an option opened
    since the last `tjs run`, and sanity and `tjs opening` read the
    corrected cost. A manual export named questrade_YYYY.csv is now
    checked for overlap.
  - RBC: the suggested EXTRACT line for US-dollar units has different
    words; a line copied from the old suggestion may match fewer rows:
    compare it with the new one.
  - Questrade Excel exports: convert again a workbook whose header
    repeats a label (the converted file is now refused, like the raw
    one) or whose ids are formatted with leading zeros. `--sheet N`
    picks a sheet named N before the index N. The converter needs the
    xlsx extra (`TAXJSON_EXTRAS=fx,xlsx` on the installer line), which
    now brings openpyxl only, not pandas (pandas still comes with the
    `fx` extra and `all`); nothing taxjson runs needs pandas through
    `xlsx`.
  - An in-kind move valued from a close cache entry whose unit cannot be
    read ("USd") is looked up again online, so its value can change;
    offline the run stops with "cannot be valued" until it is run online
    or an INKIND line is added. Offline `tjs harvest` no longer serves a
    cached quote dated after today or a boolean price, and can stop with
    "no current price in the cache": run once online. A damaged
    rate-cache record (an impossible date) is dropped, and offline runs
    have no rate for its dates until the next online run.
  - A redacted copy made by an older release can still hold a name kept
    by a misread header row (a label word, then a name split over cells:
    `Name,<first>,<last>`), a year turned into 9999, a missing
    prior-year loss record, a missing linked taxjson.toml, or an e-mail
    address in a file name: make it again with `tjs redact --force`,
    then read the whole copy before sharing it. `tjs -C inputs_redact
    redact --check` on a copy laid out as a project also reads its
    settings files, holdings/ and prior/, and exits 1 while the copy
    holds work/ or reports/ from a run of it: delete those before
    sharing.
  - The stand-alone `taxjson-apply-distributions` refuses a book holding
    several accounts' rows: run it per account, or through `tjs run`.
  - `tjs opening --force` refuses a read-only opening_*.tt (`chmod u+w`
    it first) and one that is a link leaving the project (replace the
    link with a copy).
  - A work/ gains file that holds `{}`, or whose DIVIDEND or
    DIVIDEND_IN_LIEU row lacks its amount or a date, is refused by every
    reader of work files: rebuild it with `tjs run`.
  - `tjs elect --redo` no longer clears elections of events that no
    export in the account holds, and is refused for an account with no
    corporate-action export. `tjs elect` keeps a hidden lock file
    `.manifest.json.lock` beside inputs/<account>/manifest.json (the
    project .gitignore's `.*.lock` covers it).
- **Exit statuses that changed** (a script reading the old one should
  test for nonzero):
  - `tjs sanity` exits 2 (was 1) for books it cannot read, an account
    with inputs and no gains file, a project with no gains files at all,
    and an argument it cannot use: a typo'd account, a missing file, a
    malformed ACCOUNT=FILE pair, an account or file in two groups, the
    aggregate form without both an account and a file. A script or cron
    job that read 1 as "positions differ" now sees 2 for these, and when
    none of the configured holdings files could be checked or no
    holdings/ snapshot could be compared; 1 is only a difference in
    positions. An account of taxjson.toml with holdings and no inputs is
    refused as "account 'NAME' has no inputs (inputs/NAME/ is missing):
    nothing to compare" (it read "'NAME' is not an account"; still exit
    2). No figure changes.
  - The views of the books that read work/ (`tjs shares`, `list`,
    `wash-sales`, `gains`, `positions`, `option-boundary`, `roc` /
    `roc-sum`, `divs-sum` and others) exit 2 (was 1) when a work/ file
    cannot be read, and the Error names it work/<file>. So do `tjs sum`,
    `estimate` and `plot-tax` for a work/ gains file (or the
    work/<account>_base.json the capital-gains-dividends map reads), and
    `tjs amt` and `tjs instalments` pass the estimate's 2 through. `tjs
    wash-sales` exits 2 (was 1) when work/ has no gains files, and
    `--explain` when it has no base files: run `tjs run`.
  - `tjs audit` may now exit 1 on books that passed before: a return of
    capital, split, corporate-action row, opening, dividend (gross) or
    withholding of an audited security that differs from its parsed
    broker row fails (`pool row <id> (<ACTION> <SYMBOL> <date>): AMOUNT
    cross-check FAILED ...`). Run `tjs run` and audit again; a mismatch
    that stays after a fresh run is a bug to report.
  - A manifest.json that cannot be read exits 2 (was 1) in every command
    that reads it, and `tjs elect [ACCOUNT] --json` exits 2 (was 0). A
    flag `tjs elect` refuses (a missing `--hint` value, `--set` beside
    `--pending`, an unknown option, `--event` without `--redo` /
    `--reset`) exits 2 (was 1), its message on stderr as a usage error.
  - `tjs winners` / `losers --top 0`, `tjs edge-cases --margin -1` and
    `tjs crypto-sends --set` without `=` exit 2 (was 1).
  - sell-check, buy-check, rebuy and `wash-sales --explain` exit 2 when
    a project with a registered account has no work/sheltered_base.json
    (run `tjs run`). An unreadable ticker.map exits 2 (was 1) in
    buy-check, sell-check and rebuy; harvest and wash-radar exit 2 on a
    ticker.map with a problem line (fix the line the error names);
    `wash-radar ACCOUNT` with an account not in taxjson.toml exits 2
    (was 1) and lists the configured accounts, and so does naming a
    sheltered account (was 1).
  - `tjs check-dates`: an account whose work/<account>_sources.list is
    missing or unreadable is an ERROR, exit 1: run `tjs run` to rewrite
    it.
  - `tjs audit --year` exits 1 for a close-year lock written under the
    other country. `tjs form-export` exits 2 for a manual-reporting row
    in another currency than the return's: run it on the converted gains
    files. The stand-alone `taxjson-t1135` exits 2 for a gains file with
    short/long-term terms (a US run's): pass a Canadian run's.
  - `tjs init` with a file where the year's holdings/ folder goes exits
    1 with "cannot create 2025/holdings/: it exists and is not a
    directory" before writing anything (it exited 2 after writing part
    of the project).
- **`--json`, text and files that changed:**
  - `tjs years --json`: each year has a new key `shared_not_compared`
    (a list of {file, why}; [] when everything was compared), and
    `shared_exports_changed` can also list a generic mapping (`.toml`).
  - `tjs checklist`: the Next line and some details read differently
    (they name the fix for the finding shown, and run-clean leads with
    the .tt refusal), and work/checklist_results.json entries have a
    `do` field. `--json` `commands` for explore drop `tjs staking
    --details` in a project with no crypto account; in a filed year,
    inputs-frozen lists `tjs check-filed` instead of the download
    commands. A script that matched the old Next text needs updating.
  - `tjs sanity`'s concise output no longer ends in one "! N differ;
    ..." line: it prints one `! ` line per kind of difference, each with
    its command. `sanity --details` and its "N discrepancy(ies)." line,
    which the checklist reads, are unchanged.
  - `tjs find-missing-history`: REMOVE / STALE rows have a third column
    with the line's place (`inputs/margin/hand.tt:1`), and the headings
    read "OPENING cost=unknown entries"; a script reading the rows
    should take the first two words. `tjs align --json`, `tjs years
    --diff --json` and `tjs years --json` add `accounts_only_here` /
    `accounts_only_there` (and `differs_from_newest.accounts`).
  - `tjs align --write` no longer brings over an account table that only
    the other year has, nor comments out the table of an account only
    this year has: copy or delete such a table by hand. A taxjson.toml
    an older release wrote with `# type = "..."` commented out: restore
    taxjson.toml.bak or uncomment the line, then `tjs run`.
  - `tjs edge-cases --json`: `allowed_by` has two US values, `lot_sold`
    and `replacement_used`; each `year_boundary.option_expiries` row
    gains `traded`, `units` and `outcome` (an assigned part and an
    expiring part of one series are two rows; a split series is listed
    under its successor). `tjs renames --json` events have
    `denied_not_in_cost`. The gains files have
    `inventory_year_end_basis`.
  - `tjs form-export --json`: `manual_proceeds` counts long rows only;
    the new `manual_cover_cost` totals the short covers whose proceeds
    are unknown, and each manual row carries `direction`, `cover_cost`
    and `short_sale_proceeds` (null). In the 8949 / Schedule 3 CSV, a
    MANUAL short row has blank proceeds and its amount in the cost / ACB
    column.
  - `tjs wash-sales --json` `totals.denied` (and `permanently_denied`)
    adds the rows' cents and can differ by a cent; the old figure, which
    close-year's lock records, is the new `totals.denied_unrounded`. In
    Canada the gains JSON's `wash_window` records gain `date_settle` and
    `loss_settle`, and `days_from_loss` counts settlement dates, so a
    row that settles outside the window but traded inside it is gone and
    one traded before it but settling inside is added (no figure
    changes; an older traces file keeps the old count until the next
    run).
  - `tjs wash-radar --json`: the WASHED section's `title` differs when
    its rows are ALLOWLOSS filing positions, and the radar adds
    `recent_loss_per_unit`, `recent_loss_per_unit_qty` and `recent_buy`.
    `tjs rebuy --json` rows gain `denied_closed`, and `final` can list a
    loss whose re-entry date has passed. buy-check's text "about $2.00
    of it per unit" reads "about 2.00 CAD of it per unit" (USD in a US
    project).
  - Stand-alone `taxjson-t1135 --json`: `income` and `gain` are null
    (not 0.0) for the properties of accounts no `--gains` file covers,
    and so are the per-country totals that include them; a script that
    adds them must handle null (`tjs t1135` passes every gains file).
    New top-level keys `custodians`, `gains_not_given`,
    `foreign_issuer_symbols` and `foreign_issuer_countries`, a
    `custody_account` field on custody rows, and a flag `--custodian
    ACCOUNT=COUNTRY`.
  - `tjs slip-audit --json`: each `suggestions.tt_lines` entry gains
    `shared`, and its `file` may be `../inputs/<account>/slip-audit.tt`.
    `tjs roc-sum` counts typed `.tt` `type=roc` lines as manual, not as
    broker ROC rows.
  - `tjs option-yield --json`: each row and total gains
    `shares_other_currency`; where the shares held cost another currency
    than the options, `yield_basis` is `other_currency` and `yield` /
    `annualized` are null. An option trade coded closing (IB C) with
    nothing held is counted as unknown-cost (in `closed`, `opened` ""
    and pnl null). `tjs leaps --json` / `tjs leaps-sum --json` for an
    empty window gain `taxable_gain` and `sheltered_gain` (0.0).
  - fx-cash's text tables rename ACQUIRED / DISPOSED to UNITS IN / UNITS
    OUT, GAIN(LOSS) to GAIN(LOSS) <base> and ON DEBT to ON DEBT <base>,
    and "All amounts CAD" is gone (`--json` is unchanged). `tjs cash`
    shows an undeclared base-currency move as `#CASHMOVE <date> CAD
    <amount>` with no `?`, and so does the `tt` field of its `--json`
    rows.
  - work/to_base.csv gains a 7th column (the Bank of Canada's
    publication date) on the weekend and holiday rows the Bank fills;
    readers of 5 or 6 columns are unaffected. `tjs run` rebuilds the
    file once its newest rate is over 3 days old (delete it to see the
    change at once); the evidence then names the publication date with
    "history prior date". Rates and amounts do not change.
  - A Kraken account's `reports/<account>_holdings.toml` writes each
    coin as COIN.KR, not COIN, so a tool reading it keyed on bare coin
    names needs .KR keys (portoml already uses them). In an account
    folder holding several exchanges' exports, a coin only Kraken holds
    is written ZZC.KR, and one that only an exchange with no venue
    suffix (Coinbase) holds, or that more than one exchange holds, is
    written bare (ZZC). Coins under 1e-6 units with a cost under 1 are
    left out and listed in a `# left out as dust` comment. Run `tjs run`
    to rewrite the file.
  - `reports/<account>_holdings.toml` after a full `tjs run`: units
    moved in from another of your accounts now have `total_cost` /
    `base_total_cost`, the cost `tjs list` gives, marked `cost_source =
    "blended"`, where they read 0.0; a listing whose currency is not the
    base currency gets `base_total_cost` only. A holding whose cost the
    run does not have (an `OPENING ... cost=unknown` opening, or
    moved-in units after `tjs run --account`) carries `cost_unknown =
    true` and a comment, and omits `total_cost`, `cost_per_share`,
    `base_total_cost` and `base_cost_per_share`, which read 0.0. A
    reader such as portoml now judges moved-in units at the cost you
    file, and should treat an unknown cost as unknown, not zero
    (portoml's load_cost_basis already skips a holding with no
    `base_cost_per_share`). The gains JSON inventory gains
    `unknown_cost: true` on such positions. Run `tjs run` to rewrite the
    file; nothing filed changes.
  - `reports/<account>.sum`: sales of units moved in from another of
    your accounts move from MANUAL REPORTING REQUIRED to a "MOVED IN
    FROM YOUR OWN ACCOUNT" block, and the HOLDINGS REPORT shows
    `unknown` instead of a partial or zero cost for a holding whose cost
    the account's own books lack (an own move's units, an opening at an
    unknown cost). Filed figures do not change.
  - Windowed views outside the tax year: the `--json` `basis` value
    "pre-wash, full history" is "denials within each account, full
    history". `tjs compare --json` adds `partial_now` /
    `partial_before`. audit, journals, renames, cash, slip-audit,
    reconcile-slips and handoff print the stale-books banner when the
    inputs changed since the last clean run, and a project with one
    export saved in two accounts' folders has run-clean at attention and
    a banner on every report until the copy is removed.
  - The native-currency books: after `tjs run`, a dividend whose
    withholding TAX row is in another currency has a different
    `net_amount` in work/<account>_raw.json and _raw_base.json, and in
    the net column of `tjs divs` / `tjs events` (for example 8.00 USD
    where 7.30 was shown for 10 USD with 2.70 CAD withheld at 1.35). The
    gross, the TAX rows, the base books, the .sum and every filing
    figure are unchanged. If you copied such an events line into a .tt,
    copy it again.
  - After `tjs run`, a short covered before your data (its proceeds
    unknown) no longer gets a "superficial-loss check (manual)" /
    "wash-sale check (manual)" warning: `tjs wash-sales`' MANUAL CHECK
    count drops by one for each, and the checklist's wash-reviewed step
    may close if that was its only open item. No filing figure moves.
  - US gains JSON, `option_replacement_warnings`: `option_qty` is the
    contracts bought (whole), and `covered_shares` the shares counted
    against the loss, rounded to six decimals.
  - `tjs format` now replaces two older Canadian description lines in
    taxjson.toml (option_grant_timing_since's "SET ONCE" wording,
    corporate_distributions' README wording) with the current text
    instead of keeping them as notes: a project formatted by an older
    taxjson shows them as changed once in `tjs format --check`. Values
    are not touched.
  - `tjs audit`: run `tjs run` after upgrading, so the .tt line numbers
    (the converted files' new `metadata.source_lines`) and a corporate
    action's statements (its corp file's new `metadata.statements`) are
    there; older work/ files show neither. The `pool trades` counts can
    rise: trades under an earlier ticker and across a corporate action
    are now included, and corporate-action rows are traced instead of
    counted as having no parsed row. `--json` gains `pool_other_rows`
    (checked, tied, untraced, mismatched, rows) and
    `pool_trades.untraced_rows`, and each row with no parsed row carries
    an `origin`; the texts of `scope.source_amounts` and
    `scope.not_checked` changed, and the footer's `not traced` line
    reads "rows with no parsed row (what made each: --details) and a
    sheltered account's rows: re-run only". The stand-alone
    `taxjson-audit` takes a new optional `--dated-events PATH`
    (work/dated_events.state), which `tjs audit` passes when the file
    exists.
- **Figures a planning view shows can move** (planning figures only;
  nothing filed changes):
  - wash-radar (Canada) measures a loss sale made today from its
    settlement date, and LOCKED / EXITABLE / CAUTION clear dates are the
    first trading day whose sale settles after the buy's settlement +
    30: they can move a day or more earlier, and a position can read
    RISK or CLEAR on a Friday where it read LOCKED. US clear dates that
    fell on a weekend or holiday move to the next trading day. Two
    listings booked as one security now use both exchanges' calendars:
    around a holiday only one keeps, a VIOLATION's sell-by date can be a
    day earlier and a re-entry, safe-from or clear date a day later. In
    Canada a row names its buy by the trade date, not the settlement
    date. `tjs watch` may report the moved dates once, and "advisory
    changed" for a LOCKED, EXITABLE or CAUTION row whose buy settled
    after its trade day, where only the buy's date in the text moved.
  - buy-check's "about X of it per unit": in Canada, with more than one
    loss sale in the window, it adds each sale's loss per unit, so it is
    higher ("for the first N units" when the sales differ in size); in a
    US row that mixes a long loss with a short-cover loss, the amount
    and the wait are the long loss's.
  - `tjs harvest` with IBKR running and a QUOTE line remapping a holding
    to a listing in another currency converts IBKR's quote at its own
    currency's rate: value, unrealized and verdict can change.
  - `tjs div-estimate` forecasts change for a symbol renamed during the
    history, a dividend recorded before a split and paid after it,
    withholding posted in another currency than the payment (converted
    at the books' rate, or flagged and not estimated with no rate), a
    refunded withholding (it follows its reversed payment), and combined
    broker accounts holding a short.
  - `tjs stats` / `tjs win-rates`: a US sale with any lot of unknown
    cost no longer counts as a trade, so TRADES, the win rate and
    NET_P/L can drop; in Canada, with an assigned put whose pooled
    shares were sold (in another taxable account, or in part of a larger
    holding), the share trades' P/L gives up their part of the premium,
    so NET_P/L and wins can drop. An option trade coded closing (IB C)
    with nothing held is no longer a written-option trade. On a
    registered account with `transfers = true`, a withdrawal in kind is
    no longer a trade: trade counts, win rates and the table's P/L can
    change, and the withdrawal's P/L is on its own line ("Moved in kind,
    not trades"; `moved_in_kind` in `--json`). Such a withdrawal out of
    a position with an assigned put takes its share of the premium, and
    the later sale's result changes to match; the premium's total is
    unchanged.
  - `tjs list --date` needs a `tjs run` by this release first (it reads
    the new work/.<gains file>.timeline.json files; the first run after
    upgrading recomputes each account's gains). In Canada a symbol held
    in several taxable accounts shows each account's share of the one
    s.47 ACB, not each account's own ACB, and the "OWN ACB" note is
    gone; the `--json` `basis` text reads e.g. "wash-adjusted, as of D
    by settlement date". The row fields are unchanged.
  - `tjs tips` no longer flags TFSA-US-DIV for a payer that a ticker.map
    `T1135 SYMBOL CAN` line (or the ISIN) says is not US-domiciled; a
    payer with no domicile on record reads "if its issuer is
    US-domiciled".

### v0.37.0

- **The holdings export's cost can change for a holding journaled
  between two listings** (a TSX line to its US line, a Norbert's
  gambit). Run `tjs run`: `reports/<account>_holdings.toml` gives it the
  books' cost (`base_total_cost`) and a `total_cost` in its listing's
  currency, at the journal day's rate, where it had a mixed-currency
  or market-value figure. A plan or script that read the export's cost
  reads the new one. Nothing filed changes.
- **A sheltered account's cost can rise after a move between
  brokers.** A move with a trade of the security between its legs'
  dates, or a few weeks after a listing journal with a sale between
  them, was booked as a sale and a purchase at the rows' values; it is
  now netted. Run `tjs run`: the account's `.sum` loses the gains on
  the transfer-out (and journal) dates, and the security's cost (in the
  books and `reports/<account>_holdings.toml`) carries through the
  move. A plan or script that read the holdings export's cost reads the
  new one. Nothing filed changes (a sheltered account is not on the
  return).
- **`tjs t1135` has a CAT column.** Check each foreign property's
  category before you copy the rows to the form: a fund's or trust's units
  can be another than the 2 taxjson takes for a listed security. Set one
  with `T1135 SYMBOL COUNTRY CATEGORY` in ticker.map. Two rows can also
  appear: a holding at a zero cost, and a position of unknown cost sold
  during the year (flagged "unknown ACB"). The threshold figure does not
  change. A script reading `tjs t1135 --json` finds the same keys, plus
  `category` and `category_from` on each property.
- **`tjs t1135` no longer lists a position held only short.** A written
  option bought back or left to expire during the year, or a short sale
  covered, was a property row at 0.00 cost with its gain; it is now named
  in a `! ` line instead, and its gain leaves the per-country GAIN(LOSS)
  total. If you copied those rows to a T1135, compare. Its gain is still
  in `tjs gains`. `--json` adds `short_only_symbols`.
- **`tjs tax-logic` prints a rule's later sentences as items under its
  first.** The rules and their ids are the same; a script that reads the
  text should read `tjs tax-logic --json`, which is unchanged.
- **A crypto account gets a holdings file.** The next `tjs run` writes
  `reports/<account>_holdings.toml` for each crypto account (and copies
  it to `exports/` when `exports_dir` is set). Nothing else changes.
- **Staking commissions can be explained separately from net income.**
  `tjs staking` lists rewards; `tjs staking-sum` totals them by exchange and
  coin. Re-run `tjs run` after upgrading to preserve source reward evidence
  from Coinbase and Kraken. Existing books remain readable, with missing
  commission evidence shown as unknown. This change adds evidence and
  reports; it does not change the reward income or cost calculation.
  `tjs tax-logic --ids` now states the commission assumptions explicitly.
- **Re-run `tjs run` once.** A US project's gains files gain
  `inventory_year_end` (the lots at the end of Dec 31 of the project
  year; nothing filed changes), which `tjs edge-cases` reads for the
  losses carried into the next year: until a gains file is rebuilt it
  says "held at the end of the books, which may be after <year>". Those
  rows get `as_of` `<year>-12-31` and no longer move with later trades;
  a `tax_date = "settle"` project's say "(by trade date)".
- **US `tjs carryover` can rise in the year after a locked year.** A
  wash-sale loss whose replacement another account bought and sold in
  the locked year is now in its year. Re-run `tjs carryover` and compare
  it with the carryover entered on the next return and `[carryover]
  claimed`; the lock is unchanged. `--json` adds `excluded_unknown_cost`,
  `incomplete_years` and a row's `incomplete`, and
  `first_transaction_year` is no longer null for a crypto-only project.
- **A US lock with a crypto `deferred` above 0.** In
  `filed/<year>.json`, `year_end.crypto.<SYM>.deferred` above 0 is a
  cost the run never had. Run `tjs close-year --force` in that year to
  rewrite `year_end` (the figures and the recorded filed dispositions
  are kept); the next year's `tjs handoff` then agrees.
- **Canada: a new lock's `year_end` `deferred` can be smaller** where a
  sale before Dec 31 released part of a deferral. The `acb` is the same,
  and `tjs handoff` compares only the quantity and the cost: nothing to
  do (`close-year --force` is optional, for the label).
- **`tjs close-year --filed-dispositions` refuses a row of another
  year.** A lock an older release closed with such rows has wrong
  `filed_totals` and, in Canada, a wrong net-capital-loss carry: run
  `tjs close-year --force --filed-dispositions <that year's CSV>`. A
  plain `--force` now refuses such a lock.
- **A hand-edited lock with a malformed `return_row`** fails `tjs
  check-filed` (exit 1) and is refused by the next year's readers:
  restore it from git or close the year again. check-filed's OK line
  now says the RETURN row is not recomputed.
- **Exit statuses that changed** (a script reading the old one):
  - `tjs slip-audit` exits 1 (was 0) when something could not be
    compared: `--json` `status` is `incomplete` and `not_compared` lists
    it. The checklist's `t5-t3` step is blocked or attention where it
    was done: re-run `tjs run`, or accept an IB component taxjson does
    not know with `--done t5-t3 --force`.
  - `tjs t1135` exits 1 with an Error (was 0, with income and gain 0)
    for an account with books and no gains file; `tjs sanity` with no
    arguments exits 1 (was 0, clean and complete) for an account whose
    gains file is missing or cannot be read. Run `tjs run`.
  - `taxjson-reconcile-slips` exits 2 (was 0) for a `--gains` file in
    another currency than the country's; `tjs slip-audit` always passed
    converted files.
  - `tjs check-dates` exits 1 (was 0) when a parsed source that
    `work/<account>_sources.list` names is missing (`--json` error code
    `missing`); `tjs renames` exits 1 without books (was 0, "nothing
    pending"); `tjs splits`, `tjs spinoffs`, `tjs renames` and `tjs
    journals` exit 1 on a damaged book or `cross_listings.state` (was 0,
    nothing found). Run `tjs run`.
  - `tjs check-tt` exits 1 for two known-cost OPENING snapshots of one
    symbol on two dates (was 0, "Every line parses."): keep one.
  - `tjs checklist`: with a tobase.map line the run refuses, step
    `format` is `attention` (was `review` or `done`) and `--only format`
    exits 1; the loader's "ticker.map problem" lines no longer repeat on
    stderr.
  - `tjs buy-check`, `sell-check` and `rebuy` refuse a ticker.map or
    tobase.map with a problem line, exit 2 (they answered from the rest
    of the map). Fix the line it names; treat exit 2 as "no verdict",
    not as SAFE.
  - `tjs opening --date` with an unpadded or impossible day exits 1 and
    writes nothing (was 0, and a file the run refused).
  - `tjs align --write --json` without `--all` exits 2 (it asked the
    questions on a terminal); `--write --all --json` prints JSON, not
    prose.
  - `tjs fetch --list` beside an old per-purpose file such as
    `yf_ticker.map` exits 0 (or 2 when no fetcher is installed) instead
    of 2 with the migrate refusal.
- **`--json` that changed:** `tjs transfers` `arrival` can be
  `UNCLASSIFIED` (where a damaged work/ or an unmatched leg read "own
  move"); `tjs watch` adds `incomplete` (while a book in work/ is
  missing it compares nothing: `changes` `[]`, `tracked` and
  `actionable` null; the exit status is still 0); `wash-radar`, `watch`,
  `rebuy`, `buy-check` and `sell-check` print a document with
  `not_applicable` in a project the wash rule does not reach (they
  printed a sentence); `tjs fees` adds `unlisted_small_fees`;
  `taxjson-fees-sum` takes `--until` and its meta has `until`.
- **Figures a view shows can move** (nothing filed changes):
  - `tjs plot-tax` (Canada) credits the foreign withholding the books
    record, as `tjs estimate` does, not 15%: where it is lower the
    months and the year show more tax, and a withholding posted after
    its dividend moves its credit to that later month.
  - US `tjs stats` and `tjs win-rates` count a sale that took several
    lots as one trade: TRADES, WINS, LOSSES, the rate, the averages and
    the largest win or loss can change; NET_P/L does not. `--json`
    `denied_count` and `tainted_skipped` count sales.
  - `tjs fees` totals can rise by the fees under half a cent it left
    out.
  - A `30d` / `6w` / `3m` / `1y` / `mtd` / `ytd` window ends today: rows
    dated after today leave its totals (`all` or the year keep them).
  - US `tjs renames`: `carried.book_cost` is the FIFO basis of the lots
    carried, as the books have it (it was the average cost).
- **`tjs find-missing-history --write-missing-history`** in a project
  whose `tax_date` is not the default may now write an `OPENING ...
  cost=unknown` line it skipped (a sale traded Dec 31 that settles in
  January); after the next `tjs run` that sale moves from the totals to
  the manually reported sales.
- **`tjs redact`:** a copy an older release made from input that held
  ids already shaped like placeholders (`9990…`, `U999…`) may have
  merged or swapped two accounts. Redact again (`--force`).
- **`tjs migrate`** has the same exit statuses; a refused migrate now
  leaves the shared tobase.map as it was.
- **`tjs audit` compares more, so an audit that passed can fail.** It
  now checks each sale's quantity, proceeds, cost, dates, account, term
  and lots against the saved gains file, a base-currency sale's amount
  against the broker's row, and the audited securities' buys. Run `tjs
  run` before `tjs audit` so work/ is fresh; a FAILED line that stays
  after a fresh run is worth a bug report. Nothing filed changes. The
  footer's `fx cross-check` line is now `sale amounts`, with new `pool
  trades` and `not traced` lines. `--json`:
  - with several books, `total_gain` no longer counts the unknown-cost
    (manual) sales; they are in the new `manual_reporting` (`events`,
    `qty`, `proceeds`);
  - `failed` is true when an account was not audited (exit 1), with the
    new `not_audited` and `coverage_failures`;
  - new `pool_trades` (`checked`, `tied`, `untraced`, `mismatched`) and
    `scope`; an event's `tie_out` has `mismatched`, and a manual event's
    `tie_out.ties` is false when it differs (it was always null);
  - an event's `fx` for a base-currency row carries `nominal_net`,
    `computed_net`, `book_net`, `ties` and `priced_by_fill` (it was only
    from, to and native);
  - `--json --no-trace` events have an empty `trace`; a number that is
    not finite is written as null.

### v0.36.1

- **`tjs edge-cases` reads the denied losses held at the year end from
  the year-end pools.** Re-run `tjs run` once: a gains file written
  before says "held at the end of the books, which may be after <year>"
  until it is rebuilt. Canada's gains files gain `inventory_year_end`
  (the pools at Dec 31; nothing filed changes), and the report's JSON
  gains `as_of` on each deferred row and `allowed_by` on each loss
  window across Dec 31.

### v0.36.0

- **`tjs checklist --json` is now `schema_version` 3, and `tjs years
  --json` `schema_version` 2.** v0.35.0 renamed the `skipped` status
  and mark to `forced` (in `counts`, a step's `effective` and
  `override`, and the years' `marks`) under the old numbers. Nothing
  else changed: a script that checks the version accepts the new
  number and reads `forced` where v0.34 wrote `skipped`.
- **A `.tt` `NOTOWN` line undoes a pairing that is not a move of your
  own**. A transfer-out and a transfer-in of the same
  stock and quantity in two taxable accounts (within 10 days, or 11 to
  45 days apart with no other candidate) are still paired as one move,
  and nothing changes without the line. When they are not one move
  (`tjs transfers` shows the transfer-in as `own_move`), add `NOTOWN
  <date> <symbol> <qty> <from-account> <from-date>` to a `.tt` file in
  the receiving account's folder (the slow pairing's `Own-account move`
  Info line prints it with `tjs run --details`) and run again: the
  transfer-in is booked as one from outside your books, so the ACB or
  basis of that stock and the gains on its later sales change.
- **Check a redacted copy again before sharing it.** `tjs redact
  --check` now reads a `NAME.redacted.EXT` copy (it skipped one, exit
  0, whatever it held) and passes a clean one; in a year folder it lists
  the comments of taxjson.toml and ticker.map that still hold a name
  ("Read line N of the copy"), which it kept without a word. Run `tjs
  redact --check` on a copy made by an older release, read the lines it
  lists, and fix them before sharing.
- **`tjs check-tt` names more of the lines `tjs run` refuses, and exits
  1 on them.** A `TRANSFER` or `ACQUIRED` line in a taxable account
  that the run does not net away, a `SPLIT` ratio of 0 or below, and,
  for a file named by its path, the account's checks across lines (a
  symbol opened twice at an unknown cost, a file name the run refuses)
  used to say "Every line parses.". Run `tjs check-tt` once after
  upgrading and fix what it names; `tjs checklist --run` now marks the
  ".tt lines" step attention while such a line is left. The closing
  line reads "N problems the run refuses" (was "N lines cannot be
  read"), and a FILE argument is also looked for in the project (`-C
  DIR`) and its inputs folder.
- **`tjs new-year 2027` refuses while 2026 has no year folder.** It used
  to start 2027 from the newest earlier year (2025), pointing
  `prior_year_record` at 2025's lock, so the carryforwards skipped
  whatever 2026 used. Run `tjs new-year 2026` first, then `tjs new-year
  2027`. A year an older release started that way: check its
  `prior_year_record` (`grep prior_year_record 2027/taxjson.toml`).
- **A filed year that names the shared folders again is a `Warning:`, and
  `tjs run --strict` stops on it.** A year closed with its inputs frozen
  whose `taxjson.toml` has a live `inputs_dir` or `tobase_map` again reads
  the shared exports, not its frozen copy: it was an `Info:` followed by
  OK. Delete those lines from its `[settings]` (`tjs years` names the
  year). A lock of an earlier year kept in a later year's `filed/` is no
  longer told to delete them: that year reads the shared exports rightly.

- **A usage error exits 2 in every command.** A malformed `--date` or
  time period (`tjs events 1x`), or an account name the project does not
  have or has no books for, exited 1 in some commands (`wash-radar`,
  `list`, `events`, `trades`, `divs-sum` and the other transaction
  views, `winners`, `stats`, `leaps`, `option-yield`, `ccd-sum`, `sum`,
  `fees-sum`, `wash-sales`, `find-missing-history`, `transfers`,
  `journals`) and 2 in others. All exit 2 now, as the exit-code table
  says; exit 1 stays a command's failure or finding. A script that
  tested for 1 there tests for 2.
- **US `tjs harvest`: run `tjs run` once for LT_IN.** The US books now
  carry each position's holding period start (`holding_start_date`: a
  wash-sale replacement's includes the loss shares' days), and LT_IN
  counts from it; books written before the upgrade still count from the
  purchase. `tjs harvest --json` also lists the positions it left out,
  and why, under `omitted`.
- **`tjs div-estimate 0m` (or `0y`) is refused** as `--months 0` is:
  give a window of 1 to 120 months.
- **Canada: a move of your own between two taxable accounts now shows
  in each account** (backlog TJ-0093). `tjs list`, `tjs sanity`, `tjs
  find-missing-history` and the checklist see the receiving account hold
  the moved shares (they read it short, "missing history?", and called a
  correct sale "fix before filing"). No figure you file changes: the
  pooled ACB, Schedule 3 and the superficial-loss result are as before.
  The per-account baselines change: `<account>.sum` moves the units, so
  the sender's holdings drop and the receiver's sales of them are listed
  there for manual reporting (their cost is known only in the blended
  figures). If you wrote an `OPENING … cost=unknown` line for such a
  sale, the run now says its rows never go short any more: delete it and
  run again, and the sale joins the totals at the pool's cost (while the
  line stays, the sale stays out of them, as before).
- **An in-kind move to or from a registered account that is NOT booked
  is flagged at filing time.** `tjs sum` prints a `! ` line for it,
  `sum --json` readiness carries an `in-kind-not-booked` issue (so
  `complete` is false) and the checklist's transfers step needs
  attention. A project that had such a move (the run's "in-kind
  move(s) … NOT booked" warning) shows it after the upgrade: add the
  `INKIND` line `tjs sum --details` prints, then `tjs run`.
- **`sum --json` `run_state_problems` counts one problem per problem.**
  An inputs change ("changed: …; added: …") was two entries, and two
  `run-state` readiness issues; it is one. A reader counting them sees
  fewer.
- **Report commands in a project whose last run had no input** (every
  account's folder empty) stop with "Error: the last run had no input:
  inputs/margin is empty, so it made no books", naming each empty
  folder, instead of "Run `tjs run` first" (the exit is 1, as
  before).
- **`tjs gains` in a project whose only books are crypto exits 0**
  after its "crypto account … is not shown" line (it exited 1 with
  "run `tjs run` first").

- **`tjs close-year` stops on uncommitted inputs in a git repository.**
  Inputs, `taxjson.toml` or the maps changed but not committed used to
  be locked without a word; now the close asks on a terminal and,
  piped, refuses naming `inputs-committed`. Commit them, then close; a
  script that closes on purpose passes `--yes`.
- **`tjs close-year --force` no longer locks books whose last run did
  not finish** (no `reports/`): fix the run and `tjs run` first.
- **`tjs close-year` and `tjs years` show realized and disallowed as
  the RETURN row of `tjs sum` files them** (each sale's cents), a cent
  or two from the engine totals they showed; `check-filed` still
  compares the engine totals. A year closed before this release keeps
  showing its totals until it is closed again.
- **`tjs close-year` and `tjs years --json` show income as `tjs sum`'s
  taxable SUBTOTAL adds it** (each account's DIVIDEND and PIL to the
  cent), a cent or so from the lock's total they showed; a year closed
  before shows it too. The lock and what `check-filed` compares are
  unchanged.
- **`tjs carryover` (Canada) takes the project year's NET GAIN(LOSS)
  from the RETURN row of `tjs sum`** (each Schedule 3 row's cents, as
  filed), not the books' unrounded total. A cent or two moves in that
  row and, in a loss year, in the carryforward balance after it
  (CARRYFWD BAL, "Net-capital-loss carryforward after …", `--json`'s
  `carryforward_balance`, `final_carryforward`, `available_to_apply`)
  and the T1A carry-back amounts it suggests or finds (`carryback_candidates`,
  `carried_back`, `carried_back_to`, which `tjs handoff` reads). It now
  agrees with the "Unused capital losses" of `tjs estimate` and what
  `tjs close-year` carries forward, which already used the RETURN row
  (their figures do not move). An earlier year's lock closed by this
  release gives its recorded RETURN row (`return_row`) in place of the
  per-account gain lines, a cent apart where one symbol is sold from
  two accounts. `--json` rows add `net_source` and `engine_net_gain`.
- **`tjs sum` says, above the RETURN row, when the taxable SUBTOTAL
  (or TOTAL) and the RETURN row differ** ("The SUBTOTAL adds the
  account rows, RETURN each sale's cents"): one more line in the default
  view; `--json` is unchanged.
- **`tjs estimate --json` (Canada) adds `losses_carried_back` and
  `losses_carried_forward`** to `estimate`: the part of the year's loss
  `[carryover] claimed` carries back (T1A) and the rest, the two
  figures the console prints. `losses_unused` is unchanged: the figure
  before the carry-back. A script that read `losses_unused` as the
  balance carried forward reads `losses_carried_forward`.
- **A year frozen by close-year no longer calls later years' rows of
  its exports impossible** (`tjs check-dates`, its checklist step, the
  re-close gate), and no longer reports the generated
  `crypto_sends.tt` as a changed frozen input: both need only the
  upgrade, no re-close.
- **`tjs years` shows a filed year whose last run DRIFTED.** Each drift
  check (`tjs run`, `tjs check-filed`) keeps its verdict in
  `work/filed_check.state`; `years` then shows `filed … DRIFTED` with an
  `! ` line naming `tjs -C 2024 check-filed`, and `years --json` has
  `drifted`. A filed year shows it after its next `tjs run` or
  `check-filed`.
- **A filed year's settings that differ from the newest year's are its
  own.** `tjs years` marks them `(filed)` and no longer points at `years
  --diff` for them; `tjs align --write` in a filed year warns before it
  changes the taxjson.toml and ticker.map the lock was closed with.
- **A blended account's `.sum` DIAGNOSTICS names the account of a
  message about another account's file.** The blended pass's messages
  go into every blended account's `<account>_wash.sum`; one about a
  file of another account (`inputs/margin/hand.tt:1 …` in
  `reports/ib_wash.sum`) now starts `[margin] `. The DIAGNOSTICS text
  changes once: a script or diff that reads those lines sees the tag.
  The account's own `.sum` files, and messages about the whole blend,
  are unchanged.
- **A filed year whose lock was deleted stays frozen.** While its
  taxjson.toml still carries close-year's freeze note, a year with no
  `filed/<year>.json` is no longer taken as never closed: `tjs years`
  shows `lock missing` ("restore it or run close-year again"; `--json`
  `filed` true with a `problem`), `tjs check-filed` exits 1 and `tjs
  run` warns, the checklist's lock steps are blocked, and `tjs migrate`
  leaves the year alone. Restore the lock (`git checkout --
  2024/filed/2024.json`, or a backup) or close the year again.
  `new-year` from a frozen year whose lock is missing or damaged now
  reads the shared folders; a year an older release started that way
  carries the freeze note copied from it: delete the note and set
  `inputs_dir` (and `tobase_map`) under its `[settings]`.
- **The checklist's year-end steps.** `lock-committed` needs attention
  when `.gitignore` hides the reports as filed (`filed/<year>/reports/`,
  an older scaffold's unanchored `reports/`): anchor the line as
  `/reports/` and commit them; outside any repository it names `git
  init`. `inputs-frozen` is done once the year is
  filed (a late export is an amendment), and `next-year` in a
  single-folder project names `tjs migrate --to-years`, then `new-year`.
- **`tjs winners` / `tjs losers`: a DENIED column.** When a row shown
  has a superficial-loss (US: wash-sale) denial, the table has DENIED
  before GAIN, so PROCEEDS − COST + DENIED is the GAIN; `--json` rows
  carry `denied` (COST is unchanged). A script that reads the text
  table's columns by position reads one more on such a table.
- **`tjs win-rates SYMBOL --json`:** `denied_total`, `denied_count` and
  `tainted_skipped` cover the symbols named, no longer every ticker.
- **`tjs stats` / `tjs win-rates` after `tjs run`:** a loss denied on
  an option whose replacement was exercised now counts once (the
  shares' sale recovers it), and an s.86.1 spin-off splits the
  recovered loss between the parent and the new shares as it splits
  the ACB. Their NET_P/L can move; no filed figure does.
- **`tjs audit` with a corp-action election pending:** the taxable
  accounts blended with the deferred one are not audited either (they
  have no cross-account pass to tie to) and the warning names them;
  the exit code is 1, as before. Decide the election, then `tjs run`.
- **A purchase line drafted from a transfer stated at 0 needs your
  cost.** `tjs find-missing-history --write-purchases` used to draft a
  transfer-in whose row states a book value of 0 (`NO_COST_(0_stated)`
  in `tjs transfers`) at a cost of 0.00; filled in with only its date,
  its sale was filed at a $0 cost. Now the line reads `COST  COST`. If
  you kept such a line in a `.tt` file, check its cost: unless your cost
  really was nil, put in the real one and `tjs run`.
- **Drafts you kept from IB's Basis may hold an extra line.** When the
  files bought shares between two sales coded closing, the drafts had a
  line for each sale, more than were missing. `tjs list` (or `tjs
  sanity` against the broker's holdings) shows the extra units; remove
  the line for the sale of shares the files bought.
- **A transfer-in only partly covered by `.tt` purchases is drafted**:
  the line is for the other units, at `COST` with a CHECK note.
- **`--write-missing-history` and `--write-purchases` refuse books
  older than the inputs** ("the books in work/ are older than the
  inputs ... nothing was written"): `tjs run` first. `tjs
  find-missing-history`, `tjs sanity` and `tjs transfers` open with the
  "not the clean result of the current inputs" warning then.
- **A written option booked at grant (`option_grant_timing_since`) with
  no purchase in the files** is no longer "NOT in the totals": it is
  listed under `no_purchase_in_totals` (`booked`: `short_cover`) in
  `tjs sum --json`, and `readiness` can be complete. The figures do not
  change.
- **`tjs transfers`' TYPE column** shows the kind of transfer (IB's
  `ACATS`, a crypto exchange's `withdrawal`, else `transfer-in` /
  `transfer-out`), not the broker's description; `--json`'s `type` is
  unchanged. Its `! ` lines are shorter: "N transfer-in(s) with no cost
  (…)" and "N transfer-in(s) only partly covered, NOT booked (…)", the
  fix in `--details`.
- **The checklist's sanity step needs attention when no account has a
  holdings file** and some account holds positions (it was `[m]`, to
  confirm, so `--done sanity` closed it with nothing compared). Save the
  broker's positions snapshots in `holdings/`, or accept the step
  unchecked with `tjs checklist --done sanity --force`. A project whose
  books hold no position keeps the confirm step.
- **`tjs sanity` with no holdings file:** `--json` prints a JSON document
  (`complete: false`, `uncovered_accounts`), not the text; `UNCHECKED`
  counts every account with open positions, registered ones included
  (it counted the taxable accounts with books). A script that read the
  text, or the "with books" wording, reads the new form.
- **`tjs sanity --json` has `accounts_not_checked`** (the accounts whose
  `holdings = [...]` file is missing or unreadable), and `complete` stays
  true when the only note is about a `holdings/` snapshot of an account
  compared with its own `holdings = [...]` files.
- **`tjs sanity` refuses books that are `{}` or a bare list** (`work/<account>_base.json`),
  as it refuses books that are not JSON: re-run `tjs run`.
- **Two downloads pasted into one export file are refused when they
  overlap.** A Questrade, Webull or generic-importer file whose header
  (Webull: the statement's Account Number preamble) repeats, and whose
  two parts share rows, booked the shared rows twice; the run now stops
  with "line N: the header repeats here — two downloads pasted into one
  file". Save each download as its own file in the account's folder:
  overlapping rows of two files are read once. Parts that share no row
  are read as before. Then `tjs run`: the doubled rows leave the books,
  so a filed year that read such a file changes.
- **Two Coinbase or Kraken downloads that disagree on one row are
  refused.** When overlapping downloads of one account carried a row id
  with different content (a restated price or amount), the run kept the
  version of the file whose name sorts first, with no message; it now
  stops with "row id … is in both with DIFFERENT content". Keep the
  newer download only (or correct the row) and `tjs run`.
- **A large export runs in seconds, not minutes.** Canada's
  superficial-loss check walked every row of the books for every loss
  sale (8,000 rows of one symbol: about 2.5 minutes; 50,000 rows: half an
  hour). It now reads each security's rows by date window; no figure
  changes, so a filed year does not drift. Nothing to do but `tjs run`.
- **`tjs amt` / `tjs estimate`: the Ontario share of a minimum-tax
  carryover recovery is smaller, and the surtax it saves is shown
  apart.** "Recovered: ON share" used to be the whole drop in Ontario
  tax; it is now the share deducted from basic Ontario tax (the figure
  for the provincial form's carryover line), with the surtax it saves on
  its own row. The total recovered and the tax do not change. A script
  reading `--json` finds the two parts in `recovered_provincial_credit`
  and `recovered_provincial_surtax` (`recovered_provincial` is still the
  total), and a new lock records `recovered_provincial_credit`.
- **`tjs check-filed` exits 1 on a lock whose `fx_cash_v2` close is
  damaged** (it said OK; the next year's FX-on-cash ledger refuses
  it). Restore the lock from git, or re-close that year.
- **`tjs estimate`'s INSTALMENTS line reads "=> instalments behind"**
  (it said "=> balance due April 30" for the instalments still
  owing). A script that matched the old wording needs the new one.
- **`tjs estimate` in a loss year carries forward only what is not
  carried back** when `[carryover] claimed` records a T1A carry-back
  ("Unused capital losses: … (carry forward; … carried back:
  [carryover] claimed, T1A)"), as close-year does; `--json`'s
  `losses_unused` is unchanged.
- **`tjs carryover`: a closed year with no `[carryover] claimed` entry
  shows APPLIED as what its lock applied** (it showed 0.00), and no
  longer offers that gain again.
- **FX on cash, ledger v2: a USDC reward priced in CAD.** A USDC (or
  other USD stablecoin) reward that Coinbase prices in CAD now brings
  its US dollars in at the income's CAD value. If you added a
  `CASHMOVE` line for it to clear the gap, remove the line (else the
  reward counts twice and the year is NOT COMPUTED), then re-run `tjs
  fx-cash --ledger v2`.
- **FX on cash, ledger v2: moves between your own accounts.** A chain
  of moves on one day (a to b to c) no longer makes up a debt of the
  middle account, and an own move the receiving broker books up to 7
  days before the sending one computes instead of being refused.
  Re-run `tjs fx-cash --ledger v2` before filing its figure: one
  computed with a BORROWED row for such a chain changes.
- **`close-year` with ledger v2 records a book that ends the year at
  zero.** A record written by an older release does not list it: the
  next year still asks for its `CASHOPEN <date> <cur> 0 0` line once
  (or re-close the prior year with `tjs close-year --force` there).
- **`tjs sanity` exits 0 for an s.86.1 spin-off's fraction awaiting
  its cash in lieu** on the snapshot's date (a `fraction` line, and
  `fractions_awaiting_cash_in_lieu` in `--json`), where it reported
  `QTY_MISMATCH` and exit 1.
- **`tjs spinoffs --json`** adds `fmv_currency` (the currency of
  `fmv_per_share`) and `cash_in_lieu`; its `ratio` counts a fraction
  paid in cash.
- **A `.tt` line ends at a line feed only, for every reader of it.** A
  form feed, a vertical tab or a Unicode line separator (U+2028, U+2029,
  U+0085) inside a line, often pasted into a comment, made the run's
  readers of `RENAME`, `JOURNAL`, `ALLOWLOSS`, `INKIND`, the cash lines
  and `OPENING ... cost=unknown` read the text after it as a line of its
  own and book it. Now it stays part of the comment. A project whose
  `.tt` files hold one (`grep -nP '[\x0b\x0c\x{85}\x{2028}\x{2029}]'
  inputs/*/*.tt`) can see its positions, ACB, a superficial-loss denial
  or the FX gain on cash change on the next `tjs run`; put a line you
  meant on a line of its own.
- **`tjs wash-radar --verbose` prints the full report**, as `--details`
  does (every advisory, the definitions, the scope). It used to change
  nothing; a script that passed it now gets the long form.
- **The wash radar's advisories print money as the tables do**
  (thousands separators, the base currency after it: `250.00 CAD`, not
  `$250.00`), in `wash-radar`, `watch`,
  `buy-check`, `sell-check` and the `--json` `advisory` text. The first
  `tjs watch` after the upgrade reports each such advisory as changed,
  once.
- **Re-entry dates are trading days.** `tjs rebuy`'s REBUY ON, the radar's
  COOLING / BLOCKED CLEARS and `tjs buy-check`'s safe-from date are the
  first trading day a buy no longer replaces the loss. In Canada that is
  the first day whose buy settles after the window, up to two days
  earlier than before (never a weekend); in the US a weekend date moves
  to the Monday. From that day the loss no longer shows BLOCKED or
  COOLING. The first `tjs watch` after the upgrade reports the moved
  dates, once.
- **Canada: a buy counts from its trade date in the planning views.**
  `wash-radar`, `rebuy`, `buy-check` and `sell-check` treat a buy made
  today as acquired and held before it settles, so right after a rebuy
  the loss reads VIOLATION (or the position LOCKED) at once, not a day
  or two later.
- **A file you made read-only is no longer rewritten.** `tjs format
  --write`, `format-map --write`, `migrate`, `init --force`, `ticker-map --suggest
  --write` and the other commands that rewrite taxjson.toml, ticker.map,
  tobase.map or slips.toml now refuse one you cannot write ("cannot
  write taxjson.toml: the file is read-only"); before, they replaced it
  and put the read-only mode back. To let them rewrite it, `chmod u+w`
  the file the message names.
- **`tjs fetch --list` works in any folder again.** Since v0.32.0 it
  was refused outside a project ("not a taxjson project"), so the
  installer printed an `Error:` and a blank `taxjson-fetch installed:`
  line. It reads no project; `tjs fetch` itself still needs one.

### v0.35.0

- **`tjs checklist --skip` is gone: `tjs checklist --done ID --force`.**
  A script or a habit that marked a step `--skip ID` now writes `--done
  ID --force`; a plain `--done ID` is refused while the last check flags
  the step. The `skipped` marks already in a project's `checklist.json`
  need nothing: they read as forced done marks (`[f]`, `--json`
  `effective: "forced"`); a script that read `skipped` from `--json`
  (or from `tjs years --json` `marks`) reads `forced`.
- **`tjs fetch` (IBKR Flex) works again.** Every release since the
  multi-account guard was added refused a normal single-account Flex
  download as "contains 3 account statements" (it counted the
  statement's metadata rows). After upgrading, run the fetch again;
  nothing in a project needs changing.
- **A Coinbase or Kraken trades export with one ID on two different rows
  is refused.** The second trade used to be dropped from the books with
  no message; now `tjs run` stops on the file and names both lines (an
  identical repeat is still read once). Delete the row that is a stray
  copy, or give one of two real trades a distinct ID, and re-run: a
  trade that was missing is booked, and the coin's units, cost and gains
  change.
- **`tjs fx-cash --ledger v2` refuses a prior-year close that carries a
  cost below zero, or a cost on no units** (2026-10-25 audit,
  year-end#2): figures a `CASHOPEN` line is refused for and `close-year`
  never writes. A year that computed on such a record (a damaged or
  hand-edited `filed/<year-1>.json`) is now NOT COMPUTED with a `carry`
  problem naming the book: restore the record from git, or re-close that
  year with `fx_cash_ledger = "v2"`.
- **A damaged prior-year lock, or one closed under the other country's
  law, now stops `tjs carryover`, `tjs estimate` and `tjs amt`**
  (2026-10-25 audit year-end#1, robustness#1, year-end#3, year-end#6).
  Before, the carryover ledger dropped a damaged lock with a warning
  and printed the carryforward without that year (0.00 when the books
  do not rebuild it), took the other country's lock as the filed figure
  0.00, and counted a loss twice when a lock's `year` named another
  year; the estimate and `amt` read the other country's lock as
  carrying nothing, and a minimum-tax year written twice in a lock kept
  its second amount. If one of these now stops naming a lock: restore
  it from git, re-close that year in its project, or point
  `[settings] prior_year_record` at this country's lock; then re-run
  and compare the carryforward and the estimate with the last run's.
  `tjs check-filed` and `tjs years` in the closed year now name the
  same lock damaged.
- **Transfer-ins into a taxable account are reconciled more strictly**
  (2026-10-24 audit, B03 / B04 / B40 / B41 / B42 / B50): a transfer-out
  cancels a transfer-in of the same security within 10 days (a slower
  move of your own: the next item; a departure years after an arrival
  never), a listing journal with no pair id and no ticker.map rule only
  between two listings of one root, `.tt` purchases for part of an
  arrival's units book nothing (`PARTLY_covered`, said every run) and a
  stated book value of 0 is no cost. After the upgrade, `tjs run` and
  compare `tjs transfers` with the last run's: an arrival now booked
  that was `own_move` before came from outside your books (or needs a
  `TOBASE` line joining two tickers), unless its line names a
  transfer-out of yours that could be its other end (the next item); a
  `PARTLY_covered` row needs the other units' purchase as a `.tt` line;
  a pre-split `.tt` purchase now covers the post-split units that
  arrived once its `SPLIT` line is in the `.tt` file.
- **A move of your own between two taxable accounts whose legs post 11
  to 45 days apart is one move** (2026-10-25 audit diff-engine#4): a
  transfer-in of the same stock and quantity as a transfer-out of
  another of your taxable accounts 11 to 45 days before it, neither with
  another candidate, books nothing (the shares keep their cost; a US
  project carries the sending account's lots), said as an `Own-account
  move` Info line with both dates. A build with the 10-day window alone
  booked such an arrival at the broker's book value, blending the pooled
  cost, and kept the shares in the sending account: `tjs run` again, and
  the cost and gain of their sale are the purchase's. Legs that are
  ambiguous, partly paired, in one account or further apart stay an
  arrival and a departure: the arrival's ATTENTION line names a
  departure nothing paired up to 45 days before it, and `tjs sanity`
  shows the shares held twice if they are one move.
- **US project: a `[[distributions]]` basis adjustment reaches every lot
  settled by the record date.** The row carries the record date and the
  US engine spreads it over the open lots settled by that date only; it
  is dated before a straddling SALE only, no longer before a straddling
  buy, which had put the whole amount on the lots bought before that buy.
  Re-run `tjs run`: a lot bought after a purchase that straddled a
  record date, and sold since, changes its basis and gain. Canada's pool
  is unchanged. When a trade between a straddling sale and the record
  date keeps the row from reaching exactly the record date's lots, the
  run says so (`warning: ATTENTION: [[distributions]] … misses the lots
  of the trade(s) in between`): check those lots, or enter per-lot
  `.tt` ADJUST rows.
- **An in-kind move of an option is valued and priced at the contract
  size its transfer row declares** (`multiplier`: an adjusted series'
  50, a mini's 10; else a ticker.map `MULT` line, else 100). A move of
  such an option valued from a Yahoo close was worth 100 units per
  contract: re-run `tjs run` and compare `tjs transfers` (the move's
  value and the booked row's price change; a value from an `INKIND` line
  or the broker's market value is unchanged).
- **Canada: `tjs t1135` gives a lower cost amount for shares an assigned
  put delivered, where the delivery also covered a short** (audit D02,
  `CA-RPT-12`). The shares kept were costed at their gross price; their
  share of the put's premium now lowers it, as it lowers their ACB in
  `tjs run`. Re-run `tjs t1135` and compare the maximum and year-end
  cost with a T1135 already filed: both are filing figures.
- **`tjs stats` / `tjs win-rates` count a denied superficial loss (US: a
  disallowed wash-sale loss) once.** The replacement's sale counted it
  again through the amount the rule added to its cost (s.53(1)(f) /
  §1091(d)); it now counts without it, so after a denied loss whose
  replacement was sold the views show more wins and a higher NET_P/L.
  Re-run `tjs run`: the gains files then carry each sale's
  `deferred_loss_recovered`, which the views read (a gains file written
  before the upgrade has none and keeps the old figure). No filing figure
  changes.
- **A declared in-kind move delivered in parts is booked with the plan's
  legs only when that set is the only one** among every candidate leg
  within the window — not the eight nearest. A move booked before by
  such a match may now be listed as "possibly in-kind in parts — NOT
  booked" with the legs: it is the `INKIND` line's value that books the
  taxable side; name the plan's legs with a line per part if the plan
  received them that way.
- **`tjs sanity` refuses a holdings TOML whose `[meta] holdings_count`
  is not its number of `[[holding]]` tables, or whose holding declares a
  `contract_multiplier` (or `multiplier`) that is 0 or negative.**
  It stops with an Error naming the file (exit 2) and compares nothing;
  `tjs run` ends with "holdings check could not run". Download the
  snapshot again, or fix the hand-made file.
- **`tjs sanity` refuses files of one account at different dates that
  do not each name their broker account** (two `holdings/` snapshots
  named only `margin_…` or `[meta] account = "margin"`): they were
  summed. Add `broker_account = "…"` to each file's `[meta]` (one broker
  account's snapshots are then compared one date at a time), or keep one
  snapshot per broker account.

### v0.34.0

- **`tjs checklist` no longer runs the checks: `tjs checklist --run`
  does.** A plain `tjs checklist` shows the verdicts of the last `--run`
  (kept in `work/checklist_results.json`) with when they were made and
  what changed since; until the first `--run` it lists the steps
  unchecked. A script that read `tjs checklist` or `tjs checklist
  --json` for fresh verdicts adds `--run`. `-j N` runs N slow checks at
  a time (default: the CPUs, at most 4).
- **`tjs checklist` prints the whole list before the summary.** The
  default view was the summary alone; the summary (the counts table,
  the `! ` lines, the `Next` line last) is unchanged but now follows
  the list. A script that read the default text and expected the table
  first reads it after the list; `--json` is unchanged.

### v0.33.0

- **Python 3.10 or newer is required** (was 3.9). An install on Python
  3.9 stays on its release; the installer upgrades it once a newer
  Python (3.13 down to 3.10) is first on `PATH`: macOS `brew install
  python`, Debian/Ubuntu `sudo apt-get install -y python3 python3-venv`.
  Why: the fixes to the vulnerabilities reported against the dependency
  locks (urllib3, requests, cryptography, pip, setuptools, anyio,
  soupsieve) all dropped Python 3.9, which reached end of life in
  October 2025.

### v0.32.0

- **RBC export without a `Symbol Description` column, with a name change
  booked under a temporary code: re-run `tjs run`.** The old ticker is
  now found from the buy's Description, so the rename is booked and the
  sale under the new ticker is back in the totals. A `GLOBAL <old>.TO
  <new>.TO` line you added for it can stay.
- **RBC export without a `Symbol Description` column, with an s.86.1
  spin-off: set the election again.** The parent is now found from the
  trade's Description, so the event id names its ticker
  (`…-zzp-zzs-…` instead of `…-x123456-zzs-…`): `tjs elect --pending`.
- **A closed year whose loss you carried back (`[carryover] claimed`
  under an earlier year): `tjs close-year --force` in it.** Its lock
  carried the whole loss forward; the re-close records the balance after
  the carry-back, which the next year's estimate reads.
- **A closed year locked with `--filed-dispositions` whose filed gain
  differs from the books, or a closed loss year that carried a loss back
  after an earlier loss year did: `tjs close-year --force` in it.** Its
  lock carried forward a net capital loss that was too large.
- **A filed year where you ran `tjs align --from <newer year> --write`:
  delete the live `inputs_dir` and `tobase_map` lines from its
  `[settings]`** (the commented ones under `## frozen by` stay), and if
  `tjs migrate` removed its `tobase.map`, rename `tobase.map.bak` back.
  An older `align` wrote them, so the year read the shared exports, not
  its frozen copy; its run now says so.
- **A year you locked before it ended (`tjs years` marks it `filed*`)
  with v0.31.0 or v0.31.1: `tjs close-year --force` in it, then `tjs
  run`.** That close froze a copy of the exports as they were then, so
  later trades never reached the year. The re-close thaws it (the year
  reads the shared exports again; a copy you edited is named and kept)
  and stops; the run then shows the later trades as drift.

### v0.31.1

- **Re-run `tjs run` for a year with an s.86.1 spin-off paid cash for a
  fraction (Questrade or RBC).** The fraction is now sold for the cash on
  its share of the allocated cost (`CA-CORP-05`): its gain and the new
  shares' ACB change slightly.
- **ALLOWLOSS quantities are read strictly.** A quantity with a decimal
  comma (`1,5`) was read as 15 units; it is now refused with the line
  named. Write `1.5`.
- **`[carryover] claimed`: one year spelled two ways stops the run.**
  `2023` and `02023` in one table are one tax year; keep one line.
- **Holdings TOML dates must be real days.** An `as_of`, `generated_at`
  or `acquired` such as `2025-02-30` is now refused, naming the field.
- **FX-on-cash ledger v2: two broker accounts whose hashed ids start
  alike get longer book names.** An `at=` naming the old 4-character book
  is refused, and the message lists the new names; point it at one of
  them. Books without such a clash keep their names.
- **`.gitignore`: anchor the `reports/` line.** The file `tjs init`
  wrote before this release ignores `reports/` at every depth, which
  also hides `filed/<year>/reports/`, the reports as filed that
  `close-year` keeps since v0.30.4+. In a project you keep in git,
  change `reports/` to `/reports/` (and, in the folder holding the year
  folders, add `/*/reports/`); `close-year` says so when the line is
  still there. New projects get the anchored file.
- **`tjs compare` exits 1 when an account figure moved,** even when every report file matches (it exited 0). A script reading the exit code sees a difference there.
- **An ALLOWLOSS line dated the settlement day of only some fills of a sale now names none,** and the run stops on it: date the line with the sale's trade date.
- **Refused now, named by line:** an IB dividends report with a blank GrossInBase beside a Gross, an impossible date or an amount like `1,5` (download it again); a CRA slip page whose box figure is not an amount (print it again or type the slip into slips.toml); an RBC Holdings Export whose cost column is neither a total nor per share (rename the column).
- **US projects with futures from a generic CSV with a settle column:** run `tjs run` again; a gain can change, up or down, where settle dates ran out of trade order: a partial close now takes the contract traded first (`US-FUT-01`).

### v0.30.1

- **v0.30.0 can no longer be installed; v0.30.1 is the same program.**
  An install that follows a channel (`stable`, `beta`, `latest`)
  upgrades as usual by re-running the installer. One pinned to `v0.30.0`
  (`--channel v0.30.0`, `TAXJSON_CHANNEL=v0.30.0`): pin `v0.30.1`, or
  use `--channel stable`. A clone of the repository keeps working: the
  history did not change.

### v0.30.0

- **Releases v0.15.0 to v0.29.2 were withdrawn.** The public history
  was replaced by a single starting commit, and those releases and their
  tags are gone. An install that follows a channel (`stable`, `beta`,
  `latest`) upgrades as usual by re-running the installer. One pinned to
  a withdrawn version (`--channel v0.28.4`, `TAXJSON_CHANNEL=v0.29.0`)
  can no longer re-install it: re-run the installer with
  `--channel stable` (or pin `v0.30.0`). A clone of the repository made
  before 2026-10-12 shares no history with the new one: clone it again.
- **Two engine fixes can move a filed year.** A superficial loss whose
  replacement shares came into the loss's symbol by a later rename or
  merger (Canada), and a split reported twice around a per-share
  distribution's record date, now give the correct gain; a filed year
  with either shows `filed <year> DRIFTED` on the next run
  ([troubleshooting.md](troubleshooting.md)).
- **`tjs splits` no longer fails on a split reported twice.** Two
  reports of the same split within a week are marked `TWO-SOURCES`
  (applied once, on the earlier date) and exit 0; they were marked
  `TWICE?` with exit 1, though every engine already applied them once.
  `TWICE?` and exit 1 remain for the same ratio 8 to 10 days apart.
- **Blank broker ids (Coinbase, Kraken).** Two identical rows in one
  export whose ID (Coinbase) or `txid` (Kraken) cell is blank are now
  two trades or ledger events, as in an export with no ID column. A
  row pasted into a file twice by hand is then counted twice: remove
  the copy.

### v0.29.1

- **Cached prices are fetched again once.** `harvest` and the other
  planning views keep each cached quote with the Yahoo spelling it was
  fetched under, and an entry an earlier release wrote has none: the
  first run after the upgrade fetches every price again, so an offline
  run (`TAXJSON_OFFLINE=1`) stops until you have run once online. The
  same goes for a cached close of an LSE, JSE or Tel Aviv line used to
  value an in-kind move (troubleshooting.md).
- **An opening snapshot can stop the run.** An `OPENING` line dated
  inside the tax year that would leave out a return of capital of that
  year which may go beyond the cost (a gain of that year) now stops the
  run, naming the row, as a left-out sale already did. Date the
  snapshot before that row, or drop it and give the full history.
- **Canada, futures in two taxable accounts.** The same contract held
  in more than one taxable account is now averaged across them, so a
  close can realize a different gain than before; a filed year with
  such contracts shows `filed <year> DRIFTED` on the next run. Futures
  in one account are unchanged.

### v0.29.0

- **`tjs winners` shows the winners only.** Its text view listed the
  best N and the worst N; it now lists the winners alone (gains above
  zero, best first), and `tjs losers` lists the losers (worst first).
  The total under the table is the shown side's (`WINNERS TOTAL`), with
  the year's `TOTAL REALIZED GAIN` over every ticker on the line below.
  `tjs winners --json` is unchanged; it adds the side's own totals
  (`side_*` keys). A script that read the losers from the text of
  `winners` reads `tjs losers` (or `--json`) instead.

### v0.28.2

- **Same-moment trades of two accounts follow the accounts' names.**
  Rows of two accounts at the same date and time used to follow the
  order the accounts are listed in taxjson.toml; reordering the file
  changed gains without the books being called stale. They now go in
  the accounts' name order, whatever the file's order. A sale with a
  same-moment trade of the same security in another account can move:
  a filed year then shows `filed <year> DRIFTED vs <year>.json` on the
  next `tjs run` ([troubleshooting.md](troubleshooting.md)).
- **Chained commands:** a command name after a command that can take it
  as its own argument is now that argument when it names one of the
  project's accounts (`tjs events sum` with an `[accounts.sum]`), a folder
  (`tjs init sum`) or a symbol (`tjs audit sum`); it chained before. To
  chain after such a command, write `--` between the two: `tjs events --
  sum`. `tjs run sum`, `tjs fetch run` and every chain whose word is no
  account of the project work as before. The value of `-C` is always the
  project folder, even one named like a command (`tjs -C run run sum`).

### v0.28.0

- **Shorter command output.** A command's default output is the
  essentials: a legend before each table, then only the lines to act on
  (starting `! `) or not to miss, one line each, naming the command with
  the detail. Every explanation, caveat and citation is still there
  behind `--details` (`tjs sum --details`, `tjs run --details`);
  `tjs checklist` shows the steps that need attention and the next one
  (`tjs checklist --all` is the full list); `tjs estimate` shows the
  estimate alone (`--details` puts the gains table back in front);
  `tjs years` is a table (`--details` prints each year in words).
  `--json`, the `reports/` files and the run's `work/*.diag` are
  unchanged. A script that read a note from the text output: read
  `--json`, or add `--details`. [output-style.md](output-style.md)
  describes the format, and [troubleshooting.md](troubleshooting.md)
  quotes the one-line forms.
- **`tjs close-year` asks first** when a checklist step before the lock
  needs attention: it lists them and asks on a terminal; without a
  terminal (a script, a pipe) it refuses unless you pass `--yes`.
- **`tjs init` in an empty folder named like a year refuses** (it would
  have built `2026/2026/`): run it in the folder above —
  `mkdir -p ~/taxes && cd ~/taxes && tjs init --country canada && cd 2026`.
  `tjs init --single` still makes one folder where you are.
- **`option_grant_timing_since` (Canada):** a new `taxjson.toml` leaves
  it commented out unless another year folder beside it sets it, and
  `tjs run` warns only when the books hold a written option. A new
  warning says when it is later than `year` ("option_grant_timing_since
  = 2026 is after year = 2025"): usually `year` was lowered with the key
  left as an older `tjs init` wrote it — set it to the first year you
  file under grant timing ([troubleshooting.md](troubleshooting.md)).
- **The help page's Maintainer group.** The release commands
  (`channels`, `deploy`, `promote`) are listed only on a development
  checkout; `tjs help --all` lists them everywhere, and they still run.
- **The docs moved.** README.md is a front page; its reference sections
  moved to their own pages: [commands.md](commands.md) (every command),
  [brokers.md](brokers.md) (getting each broker's files, the generic
  importer, the fetch plugin, slips), [settings.md](settings.md) (project
  files and mapping reference), [tax-rules.md](tax-rules.md) (the rules),
  [limits.md](limits.md) (what taxjson does not do),
  [glossary.md](glossary.md) and this page. KNOWN_ISSUES.md now lists open
  bugs only. A bookmark to a README section lands on the front page; the
  section is in the page above.
- New, nothing to do: `tjs init --demo ~/taxjson-demo` makes a project
  of made-up exports to try first
  ([getting-started.md](getting-started.md#1-install)).

### v0.27.1

- **One shared `tobase.map` (Canada, one folder of exports for every
  year).** The interlisted pairs file sits beside the year folders, and
  each year reads it through `[settings] tobase_map = "../tobase.map"`.
  A project made by v0.27.0 has a copy in each year folder: run
  `tjs migrate` in the folder that holds the years. Identical copies
  become one at once (each kept as `tobase.map.bak`); copies that differ
  are listed with your own lines only an older copy has, and need
  `tjs migrate --write` (the newest year's file is kept). A year folder
  with the setting and a tobase.map of its own is refused, naming both.
- tobase.map no longer carries `DISTINCT` lines for Canadian depositary
  receipts (CDRs): `tjs update-tobase-map --write` retracts the ones
  v0.27.0 wrote. Nothing in the books changes.

### v0.27.0

- **Missing history is a `.tt` line; `missing_history.json` is no longer
  read.** Units held before your files start, at an unknown cost, are
  `OPENING <date> <SYMBOL> <qty> cost=unknown [reason="..."]` lines in the
  account's inputs (`inputs/<account>/missing_history.tt`). A project that
  still has a `missing_history.json` (or the older `phantoms.json`) is
  refused by every command until you run `tjs migrate` (`--dry-run`
  first): each entry becomes a line sized as that project's last run
  opened it; with one folder of exports for every year the year folders'
  files are merged (entries the years disagree on are listed and written
  only with `tjs migrate --write`), and each file is renamed
  `missing_history.json.migrated`.
- `tjs find-missing-history --write-missing-history` no longer takes a
  file name; it writes those lines into `missing_history.tt`. The stage
  tools' `--incomplete-history` now names the project folder.
- Canada: a new project gets a `tobase.map` (the interlisted pairs that
  ship with taxjson); an older project is offered it by
  `tjs update-tobase-map`, which shows which pairs would change your books
  before it writes anything.

### v0.26.0

- **`tjs init DIR` makes one folder of exports for every year.** It
  creates `DIR/inputs/<account>/` (every year's broker exports) and the
  year's project in `DIR/<year>/`. Run commands in the year folder:
  `tjs init ~/taxes && tjs -C ~/taxes run` becomes
  `tjs -C ~/taxes/2025 run`. `tjs init --single DIR` keeps the one-folder
  layout of earlier releases. Existing projects are unchanged;
  `tjs migrate --to-years` converts one (`--dry-run` first).
- In the folder that holds the year folders, a command that needs one
  year's project is refused, naming the year folders (`cd 2025`, or
  `tjs -C 2025 ...`).
- The fetch plugin's `--positions` snapshot moved from `work/` to the
  year's `holdings/` folder, where `tjs sanity` finds it. A fetcher
  plugin of your own: downloads go to `FetchRequest.inputs`
  ([CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-broker-fetcher-tjs-fetch)).

### v0.25.0

- **Two commands were removed.** The first-run guide command is replaced
  by `tjs checklist` (every step from install to filing), and the old
  map-and-holdings scanning command by `tjs tips` (advice for next year)
  and `tjs ticker-map --suggest` (map lines to add or delete). The
  v0.25.0 section of the CHANGELOG names both. Scripts that called them
  need the new commands.
- `tjs checklist --json` is `schema_version` 2: a step's `stage` is now
  `section` ([settings.md](settings.md#tjs-checklist---json)).
- `tjs tips` exits 0 with or without tips (2 when the project cannot be
  read), and its `--json` is `schema_version` 2.

### v0.19.0

- The installer installs the taxjson-fetch plugin by default. An install
  that should not have it: re-run the installer with `_ --without-fetch`
  (remembered for later upgrades).

### v0.17.0

- **One mapping file; year data in `taxjson.toml`.** The old per-purpose
  files — `yf_ticker.map`, `crypto_ticker.map`,
  `ticker_extraction_overrides.txt`, `t1135.map` (now `QUOTE`, `CRYPTO`,
  `EXTRACT` and `T1135` lines in `ticker.map`), `claimed_losses.txt`,
  `amt_carryover.txt`, `capital_gains_dividends.map`, `distributions.map`
  (now `[carryover] claimed`, `[estimate] amt_carryover`,
  `[[capital_gains_dividends]]` and `[[distributions]]` in `taxjson.toml`)
  — stop every command until `tjs migrate` converts them (`--dry-run`
  first); each old file is renamed `<name>.migrated`.
- The local web UI (the `serve` command, the `[web]` extra) and the
  watchlist exports (`taxjson-export --seekingalpha`, `--fastgraph`,
  `--tradingview`, the `reports/exports/` files) were removed. A
  `TRADINGVIEW` line in ticker.map is ignored with a note: delete it.
- `tjs fetch` moved into the separate taxjson-fetch plugin (installed
  by default since v0.19.0).
- `taxjson` with no command prints the help page (exit 0, was 2).

### v0.15.0

- The Qt desktop app (the `gui` command, the `[gui]` extra) was removed.
  Every report it showed is a command.

## Problems an upgrade fixes

A message you see on an older release may be a bug a later release fixed.
Search both [troubleshooting.md](troubleshooting.md) and
[troubleshooting-history.md](troubleshooting-history.md) for it
(`grep -n 'text' docs/troubleshooting*.md`): every known problem is in one
of them (a bug an upgrade to the stable release or an older one fixes is
whole in the second, its title alone in the first), and an entry whose **Fixed in** is newer than
`tjs --version` is fixed by upgrading. The list below is the older form
of that record and stops at v0.28.0: check `tjs --version` against it;
if the fix is newer, upgrade first.

#### Fixed in v0.28.0
- The first run of a recent project downloads exchange rates back to 2000 ("Info: FX USD→CAD: Bank of Canada Valet for 2,400 dates, Yahoo fallback for …") — fixed in v0.28.0: the window starts a few days before the earliest date in your files
- "Warning: the same broker account (#ab12cd) feeds two taxjson accounts, qt and wb" for the exports of two different brokers that print the same account number — fixed in v0.28.0
- `tjs tips --online` advises "Add `DISTINCT QZD.US QZD.TO` to ticker.map to record this and silence the pair" for a Canadian depositary receipt (look-alike listings are never joined; a `DISTINCT` line already written is harmless) — fixed in v0.28.0

#### Fixed in v0.27.1
- "Info: 1 position(s) go short in margin's data (QZQ.TO): booked as short sales closed by a later purchase" although `missing_history.tt` opens the other listing of a TOBASE pair (QZQ.US) — fixed in v0.27.1
- "warning: inputs/margin/missing_history.tt:1 opens QZQ.TO / margin, but no row in the data has that symbol and account — nothing was applied" for a holding you simply kept (no later trade of it) — fixed in v0.27.1
- `tjs slip-audit --import-cra` hangs on a PDF instead of stopping with "pdftotext took over 60 s" — fixed in v0.27.1

#### Fixed in v0.27.0
- `tjs ticker-map --suggest` lists a pair to verify such as `TOBASE QZOR.US QZOR.TO` for a US share you hold (never add that line: it pools two companies) — fixed in v0.27.0
- `tjs t1135` lists a TSX-held `BEP.UN` (booked as `BEP.US`) under the USA, or warns "`T1135 BEP.UN.TO` matches no symbol in the books" — fixed in v0.27.0; then run `tjs update-tobase-map --write`
- `tjs update-tobase-map --write` adds back a master line you deleted, or duplicates a line you edited — fixed in v0.27.0
- `tjs update-tobase-map` lists no pair for a TSX class share or trust unit (`QZK.B.TO`, `QZR.UN.TO`) that trades over the counter in the US — fixed in v0.27.0; then run `tjs update-tobase-map --write`
- `tjs sanity`: "INCOME ON SHARES THE BOOKS DO NOT HOLD" for a dividend paid after you sold (its record date was before the sale) — fixed in v0.27.0
- `tjs sanity`: "MISSING_IN_HOLDINGS" for a position whose shares bought before your data were sold, although missing history covers them — fixed in v0.27.0

#### Fixed in v0.26.1
- With `TAXJSON_OFFLINE=1` in a US project: "taxjson-to-base-curr needs the [fx] extra for a USD target (Yahoo Finance)", then "Error: stopped at fetching currency rates (CAD, USD) (exit 1)" — fixed in v0.26.1

#### Fixed in v0.26.0
- `tjs check-dates` in a year folder: "out-of-range: … — far outside the project year 2024" for every row of a later year in the shared exports — fixed in v0.26.0

#### Fixed in v0.25.0
- `tjs run` overwrote a file outside the project that a symlink in `work/` (such as `work/loss_overrides.json`) pointed at — fixed in v0.25.0; on an older release, remove the symlinks from `work/`
- IB: "Warning: QZK.US: the broker cancelled (Ca) a trade of 6 @ 10 on …, but the original fill is in none of this account's inputs" after "Info: the broker cancelled (Ca) 4 of the QZK.US order of 10 @ 10 … The order is booked as 6" (an order cancelled in two parts booked a sale that never happened) — fixed in v0.25.0
- IB: "Warning: QZK.US: the broker cancelled (Ca) a trade of 440 @ 10 on …, but the original fill is in none of this account's inputs" after "… cancelled (Ca) 40 of the QZK.US order of 440 @ 10" (a part cancelled, then the whole order) — fixed in v0.25.0
- `tjs fetch`: an empty `questrade_2025.csv` (or `ib_flex.csv`, or the Questrade token file), "FileNotFoundError: … questrade_2025.csv.part", or "Questrade auth failed" right after another fetch succeeded, when two fetches ran at once — fixed in v0.25.0
- `tjs fetch --trim-overlap` copied the original CSV outside the project, to where an `<export>.bak` symlink pointed — fixed in v0.25.0
- `tjs slip-audit --import-cra`: a Webull T5 "from CI INVESTMENT SERVICES INC./CI SERVICES D'INVESTISSEMENT INC" is not imported: "no broker in the books by the issuer's name" — fixed in v0.25.0

#### Fixed in v0.24.2
- "Warning: 1 position at a $0 cost (1 still held): SPNW.TO (margin). Run `tjs find-missing-history`" for a spin-off you elected with `fmv_per_share=0` (now an Info: the $0 value you declared) — fixed in v0.24.2
- "Warning: ATTENTION: 99900001.csv: RBC symbol QZOLD (USD) looks renamed to QZNEW" (or the Questrade or Webull hint) while a `.tt` line `RENAME <date> QZOLD.US QZNEW.US` already declares the change — fixed in v0.24.2
- `run --fast` keeps the old result after an update that changed only taxjson's market data (no "Rebuilding everything: taxjson's code changed" line) — fixed in v0.24.2; on an older release, run once without `--fast` after updating
- `tjs elect` says "No elections recorded: lira" although the run booked a spin-off there ("sheltered account lira: spin-off … booked at $0 cost") — fixed in v0.24.2
- `tjs form-export` (or `tjs audit`) shows an ALLOWLOSS sale as an ordinary loss: no note, "disallowed 0.00", and `tjs wash-sales --explain` says "no matching gains found" — fixed in v0.24.2
- `tjs slip-audit`: a T5 typed for an IB account and IB's dividends report for the same account counted twice ("Canadian dividends … slip" twice the books) — fixed in v0.24.2
- `taxjson-form-export --csv s3.csv`: "cannot write --csv s3.csv: [Errno 17] File exists: 's3.csv.part'" — fixed in v0.24.2; on an older release, delete the leftover `.part` file once no export is running

#### Fixed in v0.24.1
- Questrade: "Info: Questrade internal symbol codes resolved (1): D0000001 → QZD.US (name match: …)" for a spun-off warrant, then "Warning: Questrade spinoff chain on … is booked under Questrade's INTERNAL code D0000001.US, not a ticker" — fixed in v0.24.1
- No "possible superficial loss across listings" warning for a pair whose own broker names both listings alike, because another account's export names one listing with other share wording ("SUBORD VTG SHS") — fixed in v0.24.1
- `tjs ticker-map --suggest` lists "QZE.US and QZE.TO share their letters but the names are not equal … — verify" for two companies that IB lists under one bare symbol — fixed in v0.24.1
- `tjs ticker-map --suggest` asks to verify a depositary receipt (CDR) or another company that uses the same letters ("if they are one security add `TOBASE QZX.US QZX.TO` …; if not, `DISTINCT QZX.US QZX.TO`"), or `tjs tips` says "US-LISTING … hold QZX.TO instead" — fixed in v0.24.1
- A broker journal split over several rows (one reference: 1000 out of QZD.TO, 600 and 400 into QZD.U.TO) is not joined, or its sale reads as missing history — fixed in v0.24.1
- A correct `TOBASE QZB.US QZA.TO` for a move from IB to Questrade left "Info: 1 position(s) go short in acct's data (QZA.US)" (in a registered account "Warning: Short position: QZA.US …"), or a QZA.US position the broker never held — fixed in v0.24.1
- Questrade or RBC: "Warning: Row check: … BUYSELL QZPIPE.US …: net_amount -44.98 is far from qty*price = 62.90 …" on a dividend reinvestment priced in the other currency (`REINV@C$…` on a USD row) — fixed in v0.24.1
- Questrade: "Warning: Short position: QZP.TO (lira): a registered account (TFSA/RRSP) cannot be short" after a dividend reinvestment (REI) on a USD row — fixed in v0.24.1

#### Fixed in v0.24.0
- "Info: 1 position(s) go short in margin's data (QZN.TO) … Until the purchase is supplied their gain is in no total" for a short sale closed within the year, or `tjs find-missing-history` counting its cover as a sale (InYrSales 2) — fixed in v0.24.0
- A transfer-in from outside your books lost its cost (no "booked at the ACB the broker states on the row" line), or an in-kind move was booked, after a journal between two listings in another account — fixed in v0.24.0
- "Info: 1 position(s) go short in b's data (QZD.U.TO)" after a Norbert's gambit in one account while another account received the same listing by transfer that day — fixed in v0.24.0
- `tjs sanity`: "QZD.U.TO MISSING_IN_TAXJSON" (or `QTY_MISMATCH` on QZD.TO) for a listing the run joined by its transfer journal — fixed in v0.24.0
- A ticker that changed twice (`RENAME` A to B, then B to C) leaves the position in B, and C goes short — fixed in v0.24.0
- "Error: SPLIT QZA.TO→QZB.TO: rename would merge a LONG position into an existing SHORT pool" with a `.tt` `RENAME … late=fold` dated before the broker's own rename row — fixed in v0.24.0
- Canada: a sale of the old ticker on the day of an evening rename row (IB's 20:25 corporate actions, a timed `.tt` SPLIT) goes short although `late=fold` is declared — fixed in v0.24.0
- A SPLIT QZA→QZB and a `RENAME` QZB→QZC on the same date: "RENAME 2025-04-01 QZB.TO QZC.TO books nothing" and QZC goes short — fixed in v0.24.0
- "RENAME 2025-04-01 QZA.TO QZB.TO books nothing" when ticker.map respells the rows (`GLOBAL QZAX.TO QZA.TO`) — fixed in v0.24.0
- A `.tt` RENAME in a securities account moved a coin in a crypto account (or the reverse) — fixed in v0.24.0
- Questrade with `transfers = true`: a currency journal (Norbert's gambit) not joined and the USD sale short, or "joined as one security by their transfer journal: QZD.TO ↔ QZD.U.TO (transfer …)" for it — fixed in v0.24.0
- `run --fast` keeps an IB ticker change dated from another account's IB statement after that statement is removed — fixed in v0.24.0; on an older release, run without `--fast`
- `tjs ticker-map --suggest`: "… not joined automatically: another name of the listings states another share or corporate form (…)" for a broker's own journal (RBC Norbert's gambit, IB InterDepot) — fixed in v0.24.0
- `tjs ticker-map --suggest`: "… not joined automatically: the legs pair with more than one other leg" (two equal gambits days apart) or "… a listing pairs with two other listings" for a broker's own journals — fixed in v0.24.0
- A move between brokers that changes the listing (RBC `TFO` out of QZP.TO, IB `ATON` into QZP.US) is not joined when a weekend falls between the two legs — fixed in v0.24.0

#### Fixed in v0.23.1
- "Error: cannot detect broker for inputs/qt/99900001.csv" (or "Questrade export is missing required column(s) 'Transaction Date'") for a file whose header looks right: it was saved with two byte-order marks — fixed in v0.23.1; on an older release, re-export the file or save it as plain UTF-8

#### Fixed in v0.23.0
- A traceback ending "AttributeError: 'NoneType' object has no attribute 'write'" after `tjs sum >&-`, or `tjs run --no-input 2>&-` stops with exit 1 and no output — fixed in v0.23.0; on an older release, redirect to `/dev/null` instead of closing the stream
- An account number inside a security name, e.g. a `tjs ticker-map --suggest` line or a join warning naming 'QZX CORP TFR TO …' — fixed in v0.23.0
