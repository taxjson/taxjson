"""`tjs checklist`: every step from install to filing, in order, each
checked for you.

One ordered list in ten sections (SECTIONS: Set up, Get your files, Build
the books, Fill the gaps, Tidy the config, Check, Results, Through the
year, Share safely, Year end). Each item has its command(s) and a
one-line why (items()). An item is either

- a CHECK (an id in STEPS / DETECTORS): a detector runs the command that
  proves it, or reads the project's files, and reports
    done       the evidence is clean
    attention  the evidence says something is wrong (fix, then re-check)
    todo       the evidence is missing (the step has not been started)
    manual     no evidence can prove it — the user confirms with
               `tjs checklist --done ID`
    blocked    a prerequisite (usually `tjs run`) is missing
    n/a        the step does not apply to this project
- or a STEP of the workflow no command can prove (STEP_RULES: install,
  init, the config's layout, the views to read ...), marked from the
  project's files the same way, or `review`: yours to run and read;
  taxjson cannot tell whether you did. A review item never keeps the list
  open.

Overrides live in `checklist.json` at the project root (commit it): an
item the user marks done keeps that mark until `--undo` or `--reset`. A
mark never hides a detector's finding: a step marked DONE whose detector
later says `attention` counts as attention (shown `[!]` with the mark
and its note beside the finding), so a stale mark cannot turn the list
green. `--done ID` is refused while the step's kept verdict is a
finding (attention or blocked); `--done ID --force` is the deliberate
"reviewed, accepted" mark (stored `"forced": true`, shown `[f]`) — the
finding stays visible beside it. The `skipped` mark of earlier releases
reads as a forced done. The first item to do (or needing attention) is
the NEXT one, named with its command on the last line.

Outside a project (no taxjson.toml) the same items are printed as a
step-by-step guide, without marks (render_guide).
The checks run only with `tjs checklist --run` (`-j N`: N slow checks
at a time, each a sub-command reading the books). Their verdicts are
stored in work/checklist_results.json (RESULTS_FILE; save_results,
load_results): a plain `tjs checklist` shows the stored verdicts,
with the marks of checklist.json applied as they are now and a line
saying when they were made and what changed since (RunInfo); with
nothing stored it lists the steps unchecked. A `--run --quick` refreshes
the fast checks and keeps the stored verdicts of the slow ones.

Every user-facing `taxjson` command is named by some item or listed in
EXCLUDED with its reason; tests/test_checklist_items.py fails when a new
command is in neither, an item names a command that does not exist, or
two items share an id.

Country: the checks are written for a Canadian return. A US project gets
the US names where an equivalent exists (1099-B for the T5008, Form
8949 / Schedule D for Schedule 3, ...) and `n/a` for the Canada-only
steps; a project with no taxable account gets `n/a` for every step that
only concerns taxable accounts. The other country's commands are left
out of a project's list.

`--json`: schema_version 3 (docs/settings.md, "tjs checklist
--json"; to_json, guide_json).
"""
from __future__ import annotations

import collections.abc as _cabc

import contextlib
import functools
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import (Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, NamedTuple,
                    Optional, Sequence, Set, Tuple, Union)

from taxjson.lib.exit_codes import EXIT_FAILURE
from taxjson.project.accounts import AccountSettings, _transfers_accounts, configured_accounts, estimate_of, typed_accounts
from taxjson.project.toml_io import decode_toml_bytes, parse_toml, read_toml
from taxjson.project.settings import Settings, settings_of
from taxjson.lib import project_layout as _PL
from taxjson.lib.run_problems import RunProblem, as_doc, from_doc, is_doc, kinds
from taxjson.lib.fingerprint_record import (BUILT_BY_OTHER_CODE, FINGERPRINT_FILE,
                                            NO_FULL_RUN_RECORDED, RUN_STARTED_FILE,
                                            SET_ASIDE_FILE,
                                            FingerprintUnreadable,
                                            _load_fingerprint_doc, built_by_other_code,
                                            recorded_booked_twice, recorded_fingerprint,
                                            solver_not_converged)
from taxjson.lib.json_contract import SCHEMAS
from taxjson.lib.readiness import COST_ROW_SAID, FILED_PASS_ONLY, UNAPPLIED_SAID
# A row that is a tax event the run could not book (its `warning: UNBOOKED:`
# line, the protocol's one spelling), counted by its row key (TJ-5663).
from taxjson.lib.brokerages.base import count_unbooked
from taxjson.model import money as M

STATE_FILE = "checklist.json"
# The last run's verdicts (save_results / load_results), in work/: the
# run's cache, never committed. Marks are not stored here (checklist.json
# is theirs); n/a is decided afresh from taxjson.toml.
RESULTS_FILE = "checklist_results.json"
RESULTS_FORMAT = "taxjson-checklist-results/1"
NOT_CHECKED = "not checked yet: `tjs checklist --run`"
# The sub-commands whose TEXT a detector reads (sanity, find-missing-
# history, elections --pending, audit, check-filed) run with --details: the
# long form, whatever their default view leaves out
# (docs/output-style.md, Essentials first).
LONG_FORM = "--details"

# The checks. (id, section, title, proves-it command, why); their place
# in the list is items()'s.
STEPS: List[Tuple[str, str, str, str, str]] = [
    ("inputs-frozen", "Get your files", "Each account's broker exports, through January of the next year",
     "tjs fetch / broker exports",
     "December trades settle in January and option closes after year end change the year."),
    ("export-coverage", "Get your files", "Each broker's exports reach the year end wherever it still holds positions",
     "tjs run (its export-coverage warnings)",
     "A broker whose exports stop while it holds positions leaves its later sales, option "
     "expiries and income out of the books — nothing else says so."),
    ("sheltered-inputs", "Get your files", "Sheltered accounts' activity present",
     "inputs/<sheltered>/",
     "RRSP/LIRA/TFSA/RESP purchases decide the superficial-loss rule for the taxable accounts."),
    ("crypto-inputs", "Get your files", "Crypto ledgers and trades for the full year",
     "inputs/<crypto>/",
     "Every disposition of a coin, including swaps and fees, is a capital event."),
    ("roc-entered", "Fill the gaps", "Return of capital (T3 box 42) entered before trusting any ACB",
     "ADJUST lines / [[distributions]] in taxjson.toml",
     "Some funds publish ROC factors only after year end; without them the ACB is overstated."),
    ("inputs-committed", "Tidy the config", "Inputs, config, maps and elections committed",
     "git status",
     "The filed books must be rebuildable years later."),
    ("run-clean", "Build the books", "Full run with zero validation errors and nothing pending",
     "tjs run",
     "A validation error means a row the engine could not book; a pending election means an account was skipped."),
    ("check-dates", "Check", "Every trade and settlement date is possible for its market",
     "tjs check-dates",
     "A date on a closed day, or a settlement before the trade, moves a sale to the wrong day's rate or the wrong year."),
    ("sanity", "Check", "Positions tie to the broker holdings",
     "tjs sanity",
     "The only acceptable differences are trades after the last export."),
    ("missing-history", "Fill the gaps", "No position with missing cost basis affects the year",
     "tjs find-missing-history",
     "Missing basis distorts the year either way: a sale with no earlier buy in the data "
     "(truncated history) is booked as a short and left out of the year, understating the "
     "proceeds and gain; shares acquired at $0 cost (an undeclared corporate action) "
     "overstate the gain by the missing basis. A sale of units an `OPENING ... cost=unknown` "
     "line opens is left out of the year too, until the line has the cost (or you report "
     "the sale by hand and mark the step done)."),
    ("renames", "Fill the gaps", "Every ticker change dated; no undeclared trade in an old ticker after its rename",
     "tjs renames",
     "A rename carries the position and cost on its date; a later trade in the old ticker is "
     "another security unless ticker.map folds it (`late=fold` / `late=separate`)."),
    ("journals", "Fill the gaps", "Every journal between two listings joined or settled",
     "tjs journals --pending",
     "A broker journal moves a position from one listing of a security to another; one the books do "
     "not pool leaves a long on one listing and a short on the other, and a sale's cost wrong."),
    ("elections", "Build the books", "No unresolved merger or spin-off election",
     "tjs elections --pending",
     "A deferred election leaves the account out of the run."),
    ("crypto-sends", "Fill the gaps", "Crypto sends classified (own wallet, gift or payment)",
     "tjs crypto-sends",
     "A crypto send that left your ownership is a disposition at fair value; only you know which sends did."),
    ("audit", "Check", "Every disposition traced and tied",
     "tjs audit",
     "The audit walks each sale from the broker row to the reported gain."),
    ("wash-reviewed", "Check", "Every superficial-loss denial reviewed",
     "tjs wash-sales",
     "A permanently denied loss (registered-account or affiliated-person repurchase) is gone from "
     "your return; make sure each is real (an affiliated person adds it to their own ACB)."),
    ("filing-positions", "Check", "Every filing position against the superficial-loss rule confirmed",
     "tjs sum (FILING POSITIONS)",
     "An ALLOWLOSS line claims a loss the rule would deny: it is your position, not the rule's "
     "test. Keep its reason and be ready to support it; delete the line to apply the rule."),
    ("option-boundary", "Check", "Year-straddling written options need no prior-year amendment",
     "tjs option-boundary",
     "Under ITA s.49 an assignment in a later year moves the premium; a filed year may need a T1-ADJ."),
    ("handoff", "Check", "Last year's closing positions carried in exactly once",
     "tjs handoff",
     "A Dec 31 trade settling in January, a dropped lot, or a correction applied to one year only makes a gain vanish or count twice."),
    ("t5008", "Results", "T5008 slips reconcile to the computed dispositions",
     "tjs reconcile-slips inputs/slips/*.csv",
     "The CRA matches Schedule 3 proceeds to the T5008s — this step prevents the review letter."),
    ("t5-t3", "Results", "T5 / T3 / NR4 slips agree with the books' income (dividends, box 18, ROC, foreign tax, "
     "interest)",
     "tjs slip-audit",
     "Trust units report on a T3, often weeks after the T5s; split-share and mutual-fund "
     "corporations report on a T5, where box 18 capital-gains dividends go on line 17400 "
     "(taxjson books them as dividends until [[capital_gains_dividends]] names them). "
     "`tjs slip-audit` compares each slip box with the books (the slips typed into "
     "inputs/slips/slips.toml or read from CRA My Account's PDFs with `tjs slip-audit "
     "--import-cra`, IB's dividends reports) and lists the lines that bring the "
     "books to the slips: payments in lieu, trust distributions dated by their record "
     "year, a T3's split (capital gains box 21, return of capital box 42). A difference "
     "you accept is answered per account by `tjs checklist --done t5-t3`; NR4 slips "
     "are compared by hand."),
    ("foreign-tax", "Results", "Foreign tax withheld taken from the slips (line 40500 / T2209)",
     "T5 box 15/16, T3 box 33/34",
     "The credit is limited to what the slips show, not what the broker rows imply."),
    ("form-export", "Results", "Schedule 3 rows exported and their total equals the report",
     "tjs form-export",
     "The export is what goes on the return; the .sum is what the engine computed — they must agree."),
    ("t1135", "Results", "T1135 filed when foreign property cost exceeded CAD 100,000",
     "tjs t1135",
     "ITA 233.3: the test is on cost at any time in the year, not year-end value."),
    ("carryover", "Results", "Net capital losses of other years applied and recorded",
     "tjs carryover, [carryover] claimed in taxjson.toml",
     "Line 25300; the ledger only knows what was claimed if you write it down — "
     "record the 100% loss applied (line 25300 divided by the inclusion rate)."),
    ("fx-cash", "Results", "FX gain on foreign cash reviewed (ITA s.39(1.1), $200 de minimis)",
     "tjs fx-cash",
     "Foreign currency is property; the net gain above $200 is a capital gain. The default "
     "ledger is NOT RELIABLE (it reads no conversions, deposits or margin balances); the "
     "opt-in ledger v2 (fx_cash_ledger = \"v2\") is under audit."),
    ("fees", "Results", "Carrying charges (margin interest) for line 22100 taken from the statements",
     "broker statements (`tjs events` lists the INTEREST rows)",
     "Interest on money borrowed to invest is deductible on line 22100; trade "
     "commissions are not (they are already in the ACB and proceeds). The "
     "account .sum's CASH INTEREST line is interest earned; its INTEREST PAID "
     "line, per currency, is the interest charged (margin interest)."),
    ("estimate", "Results", "Tax estimate and instalment position checked",
     "tjs estimate, tjs instalments",
     "A sanity check on the tax owed and on what was already paid."),
    ("amt", "Results", "Minimum tax (AMT) and its carryover checked",
     "tjs amt, [estimate] amt_carryover",
     "Minimum tax paid in the 7 preceding years is recovered against regular tax above "
     "the minimum (ITA s.120.2, line 40427), and a year where AMT binds starts a new "
     "carryover; the estimate applies one only when [estimate] amt_carryover (your notice of "
     "assessment / T691) or last year's close-year lock carries it."),
    ("filed-lock", "Year end", "Return filed and the year locked",
     "tjs close-year",
     "The lock is what check-filed and option-boundary use to detect drift and to word a T1-ADJ."),
    ("lock-committed", "Year end", "The filed/<year>.json lock committed",
     "git status filed/",
     "The lock is the record of what was filed."),
    ("noa", "Year end", "Notice of Assessment compared; net tax owing carried into next year's [instalments]",
     "prior_year_net_tax",
     "CRA charges interest on the least of the methods your figures support."),
]

# US projects: (title, command, why) replacements for steps with a US
# equivalent, or a plain string = the reason the step is n/a.
US_STEPS: Dict[str, Any] = {
    "sheltered-inputs": ("Retirement accounts' activity present", "inputs/<sheltered>/",
                         "An IRA/401(k) purchase within 30 days of a loss is a wash sale "
                         "(Rev. Rul. 2008-5) — the loss is gone for good."),
    "roc-entered": ("Nondividend distributions (1099-DIV box 3) entered before trusting any basis",
                    "ADJUST lines / [[distributions]] in taxjson.toml",
                    "Return of capital reduces basis; funds often reclassify after year end."),
    "crypto-sends": ("Crypto sends classified (own wallet or payment)",
                     "tjs crypto-sends",
                     "Paying with crypto is a sale at fair value. taxjson cannot book a US gift yet. "
                     "From 2025, an external self move needs its receiving wallet in the books (docs/limits.md)."),
    "wash-reviewed": ("Every wash-sale disallowance reviewed", "tjs wash-sales",
                      "A wash sale triggered by an IRA purchase is permanently disallowed."),
    "filing-positions": ("Every filing position against the wash-sale rule confirmed",
                         "tjs sum (FILING POSITIONS)",
                         "An ALLOWLOSS line claims a loss §1091 would disallow: it is your "
                         "position, not the rule's test. Keep its reason and be ready to "
                         "support it; delete the line to apply the rule."),
    # No s.49 year boundary in a US project (§1234 nets at the close),
    # but a contract past its expiry with no close row keeps its premium
    # or cost out of the return — the check stays (S066-15).
    "option-boundary": ("No option left open past its expiry",
                        "tjs list (option positions)",
                        "Under §1234 an expired written option's premium is a "
                        "short-term gain, and an expired long option's cost a "
                        "loss, in the expiry year; a missing expiry, exercise "
                        "or assignment row leaves either out of the return."),
    "t5008": ("1099-B (and, for crypto from 2025, 1099-DA) slips reconcile "
              "to the computed dispositions",
              "tjs reconcile-slips inputs/slips/*.csv",
              "The IRS matches Form 8949 / Schedule D to the 1099-Bs and "
              "1099-DAs — this step prevents a CP2000."),
    "t5-t3": ("1099-DIV / 1099-INT slips agree with the dividend and ROC totals",
              "tjs divs-sum, tjs roc-sum (the TAXABLE lines)",
              "Qualified vs ordinary dividends and nondividend distributions come from the slips."),
    "foreign-tax": ("Foreign tax paid taken from the 1099-DIV (box 7) for the credit (Form 1116)",
                    "1099-DIV box 7",
                    "The credit is limited to what the slips show."),
    "form-export": ("Form 8949 rows exported and their totals equal the report",
                    "tjs form-export",
                    "The export is what goes on Form 8949 / Schedule D; the .sum is what the engine computed — they must agree."),
    "t1135": "US project (T1135 is a Canadian form)",
    "carryover": ("Capital loss carryover applied and recorded (Schedule D line 21 deduction)",
                  "tjs carryover, [carryover] claimed in taxjson.toml",
                  "The ledger only knows what was claimed if you write it down — "
                  "record each year's Schedule D line 21 deduction, not the "
                  "line 6 / 14 carryover."),
    "fx-cash": ("FX gain on foreign cash reviewed (§988)", "tjs fx-cash",
                "§988 currency gains on investment cash are ordinary income; "
                "`tjs fx-cash`'s default ledger is NOT RELIABLE and the "
                "opt-in ledger v2 is under audit (the §988(e) "
                "personal-transaction exclusion is not modelled)."),
    "fees": ("Margin interest collected (Form 4952, if itemizing)",
             "broker statements (`tjs events` lists the INTEREST rows)",
             "Investment interest is deductible only when itemizing; the account "
             ".sum's CASH INTEREST line is interest earned and its INTEREST PAID "
             "line the interest charged, per currency; trade commissions are not "
             "investment interest."),
    "estimate": ("Tax estimate and estimated payments checked", "tjs estimate",
                 "A sanity check on the tax owed."),
    "amt": "US project (the US alternative minimum tax, Form 6251, is not modelled)",
    "filed-lock": ("Return filed and the year locked", "tjs close-year",
                   "The lock is what check-filed uses to detect drift after filing."),
    "noa": "US project (no Notice of Assessment)",
}

# Steps that only concern TAXABLE accounts: n/a for a sheltered-only
# project instead of blocked by artifacts that can never exist.
TAXABLE_ONLY = {"inputs-frozen", "roc-entered", "missing-history", "audit",
                "crypto-sends",
                "wash-reviewed", "filing-positions", "option-boundary",
                "handoff", "t5008", "t5-t3",
                "foreign-tax", "form-export", "t1135", "carryover",
                "fx-cash", "fees", "amt", "filed-lock", "lock-committed"}


def is_us(country: str) -> bool:
    """Strict (lib/country): an unknown or missing country raises."""
    from taxjson.lib.country import is_usa
    return is_usa(country)


def step_meta(sid: str, country: str) -> Tuple[str, str, str, str, str]:
    """(id, section, title, command, why) of a check for this project's
    country."""
    base = next(s for s in STEPS if s[0] == sid)
    if is_us(country) and isinstance(US_STEPS.get(sid), tuple):
        title, cmd, why = US_STEPS[sid]
        return (sid, base[1], title, cmd, why)
    if is_us(country) and isinstance(US_STEPS.get(sid), str):
        # An n/a step of a US project: never the Canadian title and
        # reason (T1135's ITA 233.3, the NOA's CRA interest; A2-1261).
        return (sid, base[1], "Not applicable to a US project", "-",
                US_STEPS[sid])
    return base


SYMBOL = {"done": "[x]", "attention": "[!]", "todo": "[ ]", "manual": "[m]",
          "blocked": "[b]", "n/a": "[-]", "forced": "[f]", "review": "[?]"}
NEXT_MARK = "[>]"
# Every effective status, in the order the counts are shown. `forced`:
# a `--done --force` mark over a finding (the finding stays beside it).
STATUSES = ("done", "forced", "attention", "todo", "blocked", "manual",
            "review", "n/a")
# Statuses that leave nothing to do: the exit is 0 when every item has
# one. `review` (yours to run and read) never keeps the list open.
PASSED = ("done", "n/a", "forced", "review")
# The kept verdicts a plain `--done` is refused over (`--force` marks).
FINDING_STATUSES = ("attention", "blocked")
# The marks, as checklist.json stores them: {"status": "done"} and
# {"status": "done", "forced": true}; "skipped" (before v0.35) is read
# as forced.
MARK_DONE = "done"
MARK_FORCED = "forced"


def mark_kind(ov: Any) -> Optional[str]:
    """MARK_DONE, MARK_FORCED or None for a checklist.json override
    entry (a legacy "skipped" mark is MARK_FORCED)."""
    if not isinstance(ov, dict):
        return None
    status = ov.get("status")
    if status == "skipped":
        return MARK_FORCED
    if status == "done":
        return MARK_FORCED if ov.get("forced") else MARK_DONE
    return None


def mark_text(kind: Optional[str]) -> str:
    """A mark as a person reads it: `done`, `done (forced)`."""
    return "done (forced)" if kind == MARK_FORCED else str(kind or "")


@dataclass
class Result:
    id: str
    status: str
    detail: str = ""
    override: Optional[str] = None      # MARK_DONE | MARK_FORCED
    note: str = ""
    finding: str = ""                   # detector status when an override hides it
    # The attention is a QUESTION only the user can answer (the files
    # cannot tell): a DONE mark is the answer and settles it — the
    # finding stays shown beside the mark (option-boundary's transition
    # question CA-OPT-11, export-coverage).
    question: bool = False
    # The command the summary's `! ` line names for this result, when
    # the item's first command is not the one for the problem (the
    # configure step: edit taxjson.toml, not `tjs migrate`); "-" names
    # none (the detail is the whole fix: an empty inputs folder).
    cmd: str = ""
    # What the closing Next line tells the user to do for THIS finding,
    # when the item's standing advice does not fix it (a tobase.map line
    # the run refuses: fix the line, then `tjs run` — not `tjs format`,
    # backlog TJ-0356). "" : `cmd`, else the item's advice (_do).
    do: str = ""
    # The questions asked, one key each (export-coverage: account|broker|
    # end; option-boundary: account|contract|write date): a DONE mark
    # answers the keys it recorded (question_answers) and no others — a
    # later gap or contract is a new question (apply_override).
    answers: List[str] = field(default_factory=list)
    # False for a `todo` nothing can be done about yet (the year is still
    # open, a check --quick skipped): never the NEXT item, still open.
    actionable: bool = True
    # The detector's own detail and question flag, kept when a mark's
    # text is put on them (apply_override: a question the DONE mark did
    # not answer). save_results stores these, never the marked view: a
    # stored view with the question turned off could not be answered by
    # a later mark (audit 2026-10-24 A03).
    own_detail: Optional[str] = None
    own_question: Optional[bool] = None
    # The problems `detail` joins with "; ", each whole (run-clean: the
    # run-state banner and sum --json count them; one problem's own
    # "changed: ...; added: ..." was split in two, backlog TJ-0109), each a
    # RunProblem (lib/run_problems): stored with the verdict, so `tjs
    # checklist --json` gives them as `--run` found them (`_item_json`'s
    # `problems`, backlog TJ-5872); None for a blocked step (no reports: it
    # judged nothing, TJ-5890) or a stored verdict that kept none (an older
    # taxjson wrote it).
    problems: Optional[List[str]] = field(default_factory=list)

    @property
    def effective(self) -> str:
        # A DONE mark never outranks a detector finding (README: "a mark
        # never hides a later finding"); `--done --force` is the explicit
        # accept. A question's DONE mark is its answer.
        if self.override == MARK_FORCED:
            return "forced"
        if self.override == "done" and self.status == "attention" \
                and not self.question:
            return "attention"
        # ...nor a detector that could not check anything (crashed, or
        # its prerequisite is gone): a stale mark showed [x] over a
        # crash and all_passed went true (S068-13).
        if self.override == "done" and self.status == "blocked":
            return "blocked"
        return self.override or self.status

    @property
    def passed(self) -> bool:
        return self.effective in PASSED


@dataclass
class RunInfo:
    """When the verdicts shown were made, and whether the project moved
    since (load_results). `checked` None: nothing was checked yet."""
    checked: Optional[str] = None       # ISO, the newest verdict
    oldest: Optional[str] = None        # ISO, the oldest one shown
    stale: List[str] = field(default_factory=list)   # what changed since
    version: Optional[str] = None       # the taxjson that made them
    # The kept verdicts shown that were made before a change in `stale`
    # (each verdict is judged by its own basis: a `--run --only ID`
    # refreshes one step's), and how many kept verdicts are shown.
    stale_steps: List[str] = field(default_factory=list)
    stored: int = 0

    @property
    def never(self) -> bool:
        return self.checked is None


@dataclass(frozen=True)
class RunHelpers:
    """The run's own readers three steps ask, built by cli
    (cli/checklist_run.checklist_run_helpers): lib may not import the run's code,
    the commands and the pipeline (step 8 of the architecture plan).
    `double_roc(root, accounts, year)` the ROC rows entered both in the books
    and in [[distributions]] (roc-entered); `crypto_broker_files(root, cfg)`
    the crypto accounts' exports (crypto-sends: which are parsed);
    `fx_cash_status(root, work)` the fx-cash figure a mark reviews
    (question_answers)."""
    double_roc: Callable[[Path, Any, str], List[str]]
    crypto_broker_files: Callable[[Path, Dict[str, Any]], Any]
    fx_cash_status: Callable[[Path, Path], Any]


class RunHelpersMissing(TypeError):
    """A Ctx (or a question_answers call) without the run's readers that a
    step needs: a programming error, so it stops the command, never a
    "blocked" verdict (_run_detectors re-raises it): close-year keeps only
    the attention items and would have locked without the check (backlog
    TJ-3532)."""


def _run_helpers(ctx: "Ctx") -> RunHelpers:
    """ctx.run, refused when the Ctx was built without it (a step would
    otherwise judge the books without the run's own check)."""
    if ctx.run is None:
        raise RunHelpersMissing("checklist Ctx built without run=: pass "
                                "cli/checklist_run.checklist_run_helpers()")
    return ctx.run


@dataclass
class Ctx:
    root: Path
    cfg: Dict[str, Any]
    year: int
    today: date
    run_sub: Callable[..., Tuple[int, str, str]]
    # Why the strict loader (pipeline/config.load_config) refuses this
    # taxjson.toml, read leniently instead ("" = it loads): the
    # configure item says it and the checks are blocked until fixed.
    config_error: str = ""
    # The run's readers three steps ask (RunHelpers; cli builds them).
    run: Optional[RunHelpers] = None
    # The running taxjson's package fingerprint, asked when run-clean
    # compares it with the last full run's record (pipeline/freshness
    # `package_fingerprint`, which cli hands in: lib may not import the
    # pipeline; backlog TJ-5613). None (a test's Ctx): not compared.
    package_fingerprint: Optional[Callable[[], str]] = None
    cache: Path = field(init=False)
    reports: Path = field(init=False)

    def __post_init__(self) -> None:
        self.cache = self.root / "work"
        self.reports = self.root / "reports"

    @functools.cached_property
    def settings(self) -> Settings:
        """The [settings] table, typed: `tjs checklist` reads the file raw so a
        broken project still gets its list, so the object is built here, once,
        from whatever the table holds (no coercion; a missing key is None). Read
        once, when first asked for: a later write into `cfg["settings"]` is not
        seen (TJ-1630)."""
        return settings_of(self.cfg)

    @functools.cached_property
    def accounts(self) -> Dict[str, AccountSettings]:
        # The tables only: a leniently read taxjson.toml (config_error)
        # can hold `margin = 42`, which every `a.get(...)` died on
        # (audit 2026-10-24 A16).
        return configured_accounts(self.cfg.get("accounts"))

    def sub(self, *argv: str, timeout: int = 900) -> Tuple[int, str, str]:
        return self.run_sub(list(argv), timeout=timeout)


# ------------------------------------------------------------------ helpers
def has_books(ctx: Ctx) -> bool:
    """work/ holds a run's files. A work/ holding only the checklist's
    own results file (RESULTS_FILE, written by `--run` before any
    `tjs run`), the records' folder, a lock or what `tjs clean` keeps
    (lib/clean.holds_books) is no work/ for the detectors that ask."""
    from taxjson.lib.clean import holds_books
    return holds_books(ctx.cache)


def _data_files(folder: Path) -> List[Path]:
    """The activity files `tjs run` actually reads: .csv and .tt
    directly in the folder. Counting .xlsx/.txt too marked an account
    whose only file was an unread spreadsheet as present (R1-248)."""
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and not _skipped_input(p)
                  and p.suffix.lower() in (".csv", ".tt"))


# Spreadsheet suffixes a broker export may arrive in; none is read by
# `run` (pipeline/config.SPREADSHEET_SUFFIXES is the same list, A2-1156).
SPREADSHEET_SUFFIXES = (".xlsx", ".xls", ".xlsm", ".ods", ".numbers")


def _base_docs_checked(ctx: Ctx, names: List[str]
                       ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """(readable base books by account, the work/ files that exist but
    cannot be read). A detector must not compute a count or a date from
    the readable SUBSET and call it the project's (S066-19, S067-04:
    a truncated margin_base.json made roc-entered count 0 ADJUST rows
    and inputs-frozen date the books by the other accounts)."""
    out: Dict[str, Dict[str, Any]] = {}
    bad: List[str] = []
    for n in names:
        f = ctx.cache / f"{n}_base.json"
        if not f.is_file():
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bad.append(f"work/{f.name}")
            continue
        if not isinstance(doc, dict):
            bad.append(f"work/{f.name}")
            continue
        out[n] = doc
    return out, bad


def orphan_work_accounts(root: Path, known) -> List[str]:
    """Account names with a work/<name>_base.json that taxjson.toml no
    longer configures (a renamed or removed account). Their artifacts
    keep matching the discovery globs (resolve_gains_files, fees
    --cache, the audit's --source scan), so every aggregate counts them
    a second time (2026-09 audit; A2-1165: `run --strict` and run-clean
    now stop on them)."""
    known = set(known)
    names = set()
    try:
        bases = list((root / "work").glob("*_base.json"))
    except OSError:
        return []
    for p in bases:
        if p.name.startswith(".") or p.name == "sheltered_base.json":
            continue
        nm = p.name[:-len("_base.json")]
        if nm.endswith("_raw"):
            # `S_raw_base.json` is usually account S's raw-books
            # artifact — but only skip it when that S actually exists,
            # or a REAL account named `ib_raw` would never be flagged.
            parent = nm[:-len("_raw")]
            if parent in known or (root / "work" / f"{parent}_base.json").exists():
                continue
        names.add(nm)
    return sorted(names - known)


def _git(root: Path, *args: str) -> Tuple[int, str]:
    """git in the user's project, hardened against a hostile .git/config:
    core.fsmonitor and hooks can execute arbitrary commands, and a status
    call must not take locks (2026-09 security audit)."""
    try:
        p = subprocess.run(["git", "-c", "core.fsmonitor=false",
                            "-c", "core.hooksPath=/dev/null",
                            "-C", str(root)] + list(args),
                           capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=60,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return p.returncode, (p.stdout or "")


# Repo-local git config that makes `git status` run a command (a clean /
# smudge / process filter, picked by .gitattributes) or read attributes
# from elsewhere; diff textconv / command are refused too (2026-10
# security review M3). The user's own global / system config (git-lfs)
# is trusted.
_GIT_COMMAND_KEYS = (r"^(filter\..*\.(clean|smudge|process)"
                     r"|diff\..*\.(textconv|command)"
                     r"|core\.attributesfile)$")


# `git config --get-regexp`'s own exit code when no key matches: git's,
# not one of taxjson's exit codes (lib/exit_codes).
_GIT_CONFIG_NO_KEY = 1


def _git_refusal(root: Path) -> Optional[str]:
    """Why the git checks are not run in this repository (a repo-local
    config key that would make git run a command), or None. Reading
    the config runs nothing."""
    code, out = _git(root, "config", "--show-scope", "--includes",
                     "--get-regexp", _GIT_COMMAND_KEYS)
    if code not in (0, _GIT_CONFIG_NO_KEY):     # git before 2.26: no scope
        code, out = _git(root, "config", "--local", "--includes",
                         "--get-regexp", _GIT_COMMAND_KEYS)
        out = "".join(f"local\t{ln}\n" for ln in out.splitlines())
    for ln in out.splitlines():
        scope, _, rest = ln.partition("\t")
        key = rest.split(None, 1)[0] if rest.strip() else ""
        if key and scope not in ("global", "system", "command"):
            return (f"not checked: this repository's own git config sets "
                    f"{key}, a command git would run — remove it "
                    f"(`git config --unset {key}`) or check `git status` "
                    f"yourself")
    return None


def _git_status(root: Path, *paths: str) -> Tuple[int, str]:
    """`git status --porcelain -- paths` with no submodule recursion
    (a submodule's own config is not looked at)."""
    return _git(root, "status", "--porcelain", "--ignore-submodules=all",
                "--", *paths)


def _is_git_repo(root: Path) -> bool:
    code, out = _git(root, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


# A captured message's program name and label: a detail shows the
# message only (docs/output-style.md: no label behind a program name).
_MSG_PREFIX = re.compile(r"^(?:(?:taxjson|tjs)[\w -]*:\s+)?"
                         r"(?:(?:error|warning|note):\s+)?")


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return _MSG_PREFIX.sub("", lines[-1]) if lines else ""


_ERROR_LINE = re.compile(r"^(?:(?:taxjson|tjs)[\w -]*:\s+)?error:\s", re.I)


def _error_line(text: str) -> str:
    """A failed command's last error line, else its last line: `tjs
    audit` names what it left unaudited after the error that stopped it,
    and the error is what to fix (backlog TJ-3014)."""
    errs = [ln for ln in text.splitlines() if _ERROR_LINE.match(ln.strip())]
    return _last_line(errs[-1] if errs else text)


def _accounts_of(ctx: Ctx, kind: str) -> List[str]:
    out = []
    for name, a in ctx.accounts.items():
        if kind == "taxable" and a.taxable and not a.crypto:
            out.append(name)
        elif kind == "sheltered" and a.sheltered:
            out.append(name)
        elif kind == "crypto" and a.crypto:
            out.append(name)
    return out


def _rbc_as_of_by_account(paths: List[Path]) -> List[Tuple[str, str]]:
    """[(' of account 12***' or '', latest as-of ISO)] for the RBC
    exports among `paths`: the latest "Activity Export as of" date per
    RBC account (rows' Account column; a file without one counts for
    every account of the folder)."""
    from taxjson.lib.brokerages.rbc_direct import (
        _mask_account, _norm_account, rbc_export_as_of, read_rbc_rows)
    per: Dict[str, str] = {}
    shared: List[str] = []                 # as-of of files with no Account
    for p in paths:
        asof = rbc_export_as_of(p)
        if not asof:
            continue
        try:
            exp = read_rbc_rows(p)
            accts = {_norm_account(r.account) for r in exp.rows
                     if r.account.strip()}
        except Exception:                               # noqa: BLE001
            accts = set()
        if not accts:
            shared.append(asof)
        for a in accts:
            per[a] = max(per.get(a, ""), asof)
    if not per:
        return [("", max(shared))] if shared else []
    many = len(per) > 1
    return [((f" of account {_mask_account(a)}" if many else ""),
             max([v] + shared)) for a, v in sorted(per.items())]


def _rbc_inputs_cover(paths: List[Path], cutoff: str) -> Tuple[bool, List[Path]]:
    """Positive January coverage when every recognized CSV is an RBC
    export: (proven, unranged).

    Proven: each broker account has its own export whose "Date Range:"
    line spans January 1 to the cutoff, downloaded on or after it (a late
    download cannot extend an explicit shorter range). Unnamed exports
    never certify named accounts. Other formats need their usual checks.

    An export with no "Date Range" line proves nothing (the owner's
    ruling on backlog TJ-5612): RBC need not write the range asked for,
    so one taken after the cutoff may still stop short of January. When
    such exports are all that is missing for proof (each would cover its
    accounts if it held everything to its as-of date), `unranged` names
    them, for the step to say; else it is empty.
    """
    import csv as _csv
    from taxjson.lib.brokerages.rbc_direct import (
        _export_span, _norm_account, RbcFormatError, read_rbc_rows)
    csvs = [p for p in paths if p.suffix.lower() == ".csv"]
    if not csvs:
        return False, []
    january_start = cutoff[:7] + "-01"
    known: set[str] = set()
    covered: set[str] = set()
    unranged: Dict[str, List[Path]] = {}
    for path in csvs:
        try:
            exp = read_rbc_rows(path)
        except (OSError, RbcFormatError, _csv.Error):
            return False, []
        if exp.date_range_stated and not exp.date_range[0]:
            return False, []
        dates: Dict[str, List[str]] = {}
        for row in exp.rows:
            dates.setdefault(_norm_account(row.account), []).append(row.date)
        if not dates:
            return False, []
        known.update(dates)
        for account, ds in dates.items():
            lo, hi = _export_span(exp, ds)
            if exp.as_of >= cutoff and lo <= january_start <= cutoff <= hi:
                if exp.date_range[0]:
                    covered.add(account)
                else:
                    unranged.setdefault(account, []).append(path)
    if not known or ("" in known and len(known) > 1):
        return False, []
    if known <= covered:
        return True, []
    if known <= covered | set(unranged):
        return False, sorted({p for a in known - covered for p in unranged[a]})
    return False, []


# ---------------------------------------------------------------- detectors
def _filed_after_year_end(ctx: Ctx) -> bool:
    """The project's year is filed: its filed/<year>.json lock is there
    and was not taken before the year ended (a lock that cannot be read
    counts: the year was closed; the lock steps say what is wrong; so
    does one deleted while taxjson.toml still carries the freeze note,
    backlog TJ-0263)."""
    return _year_filed(ctx.root, ctx.year)


def _year_filed(root: Path, year: int) -> bool:
    """_filed_after_year_end for the project at `root`, tax year
    `year` (the list's view reads it too: TJ-0264)."""
    lock = Path(root) / "filed" / f"{year}.json"
    if not lock.is_file():
        return _PL.lock_missing_frozen(root, year)
    try:
        doc = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    from taxjson.lib.filed_locks import partial_year_note
    return not partial_year_note(doc, year)


def d_inputs_frozen(ctx: Ctx) -> Result:
    """The exports reach January of the next year (_inputs_reach); once
    the year is filed, the books are the exports as filed, so a gap is
    said, never a download into the frozen inputs/ (backlog TJ-0143)."""
    r = _inputs_reach(ctx)
    if r.status in ("attention", "todo") and _filed_after_year_end(ctx):
        return Result("inputs-frozen", "done",
                      f"filed with the exports as they were at close-year "
                      f"({r.detail}); an export added now is an amendment")
    return r


def _inputs_reach(ctx: Ctx) -> Result:
    missing = [n for n in ctx.accounts
               if not _data_files(_PL.inputs_dir(ctx.root) / n)
               and ctx.accounts[n].taxable]
    if missing:
        return Result("inputs-frozen", "todo",
                      f"no activity files in inputs/{', inputs/'.join(missing)}")
    docs, bad = _base_docs_checked(
        ctx, _accounts_of(ctx, "taxable") + _accounts_of(ctx, "crypto"))
    if bad:
        return Result("inputs-frozen", "blocked",
                      f"cannot read {', '.join(bad)} — its latest activity "
                      f"is unknown; re-run `tjs run`")
    if not docs:
        return Result("inputs-frozen", "blocked", "no work/*_base.json — run `tjs run`")
    latest = ""
    for d in docs.values():
        for t in d.get("transactions") or []:
            latest = max(latest, str(t.get("date_settle") or t.get("date") or ""))
    cutoff = date(ctx.year + 1, 1, 31)
    try:
        latest_d = date.fromisoformat(latest[:10]) if latest else None
    except ValueError:
        latest_d = None
    # Per statement, not across every source (audit S063-22): an RBC
    # export carries the date it was taken ("Activity Export as of
    # ..."), and an account whose latest export predates the cutoff
    # cannot hold the rest of the year — another broker's later rows
    # used to certify it.
    early = []
    for n in _accounts_of(ctx, "taxable"):
        # Per RBC ACCOUNT (the Account column), as the parser judges it:
        # one label may hold two RBC accounts' exports, and B's later
        # export certified A's early one (A2-1147).
        for who, asof in _rbc_as_of_by_account(
                [p for p in _data_files(_PL.inputs_dir(ctx.root) / n)
                 if p.suffix.lower() == ".csv"]):
            if asof < cutoff.isoformat():
                early.append(f"{n} (RBC export{who} as of {asof})")
    # IB statements carry their Period: an account whose statements stop
    # before Dec 31 of the year — or hold none of it — cannot hold the
    # rest of it (audit A2-0262, the RBC twin above).
    from taxjson.lib.brokerages.ib_extractor import ib_year_coverage
    from taxjson.lib.brokerages.base import decode_broker_text
    ib_short = []
    for n in _accounts_of(ctx, "taxable"):
        _ib = []
        for p in _data_files(_PL.inputs_dir(ctx.root) / n):
            if p.suffix.lower() != ".csv":
                continue
            try:
                head = decode_broker_text(p.read_bytes(), p.name)[:64]
            except (OSError, UnicodeError, ValueError):
                continue
            if head.lstrip().startswith("Statement,Header"):
                _ib.append(p)
        for acct, end in ib_year_coverage(_ib, ctx.year):
            who = f" {acct}" if acct else ""
            ib_short.append(
                f"{n} (IB statements{who} end {end.isoformat()})" if end
                else f"{n} (no IB statement{who} covers {ctx.year})")
    if ib_short:
        if ctx.today <= date(ctx.year, 12, 31):
            return Result("inputs-frozen", "todo",
                          f"year still open — {', '.join(ib_short)}; "
                          f"download the rest of {ctx.year} after it ends",
                          actionable=False)
        return Result("inputs-frozen", "attention",
                      f"{', '.join(ib_short)} — {ctx.year} activity after "
                      f"it is not in the books; download the statement "
                      f"that covers the rest of the year")
    if early:
        if ctx.today <= cutoff:
            return Result("inputs-frozen", "todo",
                          f"year still open — {', '.join(early)}; "
                          f"re-export after {cutoff.isoformat()}",
                          actionable=False)
        return Result("inputs-frozen", "attention",
                      f"{', '.join(early)} was taken before "
                      f"{cutoff.isoformat()} — activity after it is not in "
                      f"the books; re-export the account")
    if latest_d and latest_d >= cutoff:
        return Result("inputs-frozen", "done", f"latest activity {latest[:10]}")
    quiet = _quiet_january(ctx, docs, latest, cutoff)
    if quiet is not None:
        return quiet
    if ctx.today <= cutoff:
        return Result("inputs-frozen", "todo",
                      f"year still open — latest activity {latest[:10] or '?'}; "
                      f"re-export after {cutoff.isoformat()}",
                      actionable=False)
    # The cutoff, not "January is not in the books": a January trade
    # before the 31st is in them (backlog TJ-0188).
    return Result("inputs-frozen", "attention",
                  f"latest activity {latest[:10] or '?'} — not through "
                  f"{cutoff.isoformat()} yet")


def _quiet_january(ctx: Ctx, docs: Dict[str, Any], latest: str,
                   cutoff: date) -> Optional[Result]:
    """inputs-frozen with no activity at or after `cutoff`, once it has
    passed: done when RBC exports prove every checked account's January
    (_rbc_inputs_cover, backlog TJ-5388); attention naming the exports
    with no "Date Range" line when only they could prove it (what such
    an export holds is unknown: the owner's ruling on TJ-5612); None
    when the exports prove nothing (the step's usual verdict)."""
    required = _accounts_of(ctx, "taxable") + _accounts_of(ctx, "crypto")
    if ctx.today <= cutoff or not required or not all(
            n in docs and isinstance(docs[n].get("transactions"), list)
            for n in required):
        return None
    end = cutoff.isoformat()
    unranged: List[str] = []
    for n in required:
        proven, files = _rbc_inputs_cover(
            _data_files(_PL.inputs_dir(ctx.root) / n), end)
        if not proven and not files:
            return None
        unranged += [f"inputs/{n}/{p.name}" for p in files]
    if not unranged:
        return Result("inputs-frozen", "done",
                      f"RBC export coverage reaches {end} "
                      "for every checked account, including a quiet January")
    one = len(unranged) == 1
    fix = (f"re-export with a Date Range through {end}, or accept "
           f"{'it' if one else 'them'}: `tjs checklist --done inputs-frozen --force`")
    return Result("inputs-frozen", "attention",
                  f"latest activity {latest[:10] or '?'}; "
                  f"{', '.join(unranged)} {'states' if one else 'state'} no "
                  f"Date Range: whether {'it holds' if one else 'they hold'} "
                  f"everything to {end} is unknown — {fix}", do=fix)


def d_export_coverage(ctx: Ctx) -> Result:
    """Each account's exports from each broker reach the tax year's end
    (today in the running year) wherever that broker still holds
    positions in the account (lib/export_coverage). A question when the
    end is read from the last row only: a DONE mark answers it."""
    from taxjson.lib import export_coverage as EC
    names = [n for n, a in ctx.accounts.items() if not a.crypto]
    if not names:
        return Result("export-coverage", "n/a", "no broker account")
    if not any((ctx.cache / f"{n}_base.json").is_file() for n in names):
        return Result("export-coverage", "blocked",
                      "no work/*_base.json — run `tjs run`")
    gaps = [g for g in EC.find_gaps(ctx.root, ctx.cfg, today=ctx.today)
            if not g.info]
    if gaps:
        # A question whatever the end was read from: only the user knows
        # the broker had no later activity (an account not used after an
        # RBC as-of date). A DONE mark answers the gaps it recorded.
        return Result("export-coverage", "attention", EC.detail(gaps),
                      question=True, answers=sorted({g.key for g in gaps}))
    return Result("export-coverage", "done",
                  "every broker with open positions has exports to "
                  + ("today" if ctx.today <= date(ctx.year, 12, 31)
                     else f"{ctx.year}-12-31"))


def d_sheltered_inputs(ctx: Ctx) -> Result:
    names = _accounts_of(ctx, "sheltered")
    if not names:
        return Result("sheltered-inputs", "n/a", "no sheltered account configured")
    empty = [n for n in names if not _data_files(_PL.inputs_dir(ctx.root) / n)]
    if empty:
        # US: an IRA's repurchase (Rev. Rul. 2008-5), never Canada's
        # affiliated persons (A2-1260).
        unseen = ("IRA/retirement-account purchases unseen"
                  if is_us(ctx.settings.country)
                  else "affiliated purchases unseen")
        return Result("sheltered-inputs", "attention",
                      f"empty: {', '.join(empty)} — {unseen}")
    return Result("sheltered-inputs", "done", ", ".join(names))


def d_crypto_inputs(ctx: Ctx) -> Result:
    names = _accounts_of(ctx, "crypto")
    if not names:
        return Result("crypto-inputs", "n/a", "no crypto account configured")
    empty = [n for n in names if not _data_files(_PL.inputs_dir(ctx.root) / n)]
    if empty:
        return Result("crypto-inputs", "todo", f"empty: {', '.join(empty)}")
    return Result("crypto-inputs", "done", ", ".join(names))


def d_roc_entered(ctx: Ctx) -> Result:
    docs, bad = _base_docs_checked(ctx, _accounts_of(ctx, "taxable"))
    if bad:
        return Result("roc-entered", "blocked",
                      f"cannot read {', '.join(bad)} — its ADJUST rows "
                      f"cannot be counted; re-run `tjs run`")
    # The year an ADJUST lowers the cost in: a Canadian trust's ROC on
    # its record date (CA-INC-DATE-ROC-TRUST) — roc-sum's window, not the
    # pay date (A2-0680).
    try:
        from taxjson.lib.income_dating import IncomeRules
        rules = IncomeRules.from_settings(ctx.settings)
        when = rules.row_date
    except Exception:                                   # noqa: BLE001
        def when(t):
            return str(t.get("date") or "")
    adjust = sum(1 for d in docs.values()
                 for t in (d.get("transactions") or [])
                 if isinstance(t, dict) and t.get("action") == "ADJUST"
                 and str(when(t) or "").startswith(str(ctx.year)))
    dmap = bool((getattr(ctx, "cfg", None) or {}).get("distributions"))
    detail = (f"{adjust} ADJUST row(s) in {ctx.year}; [[distributions]] "
              f"{'present' if dmap else 'absent'}")
    if dmap:
        # The same ROC in the books and in the map lowers the ACB twice
        # (A2-0361): roc-sum warned, this step said nothing.
        import contextlib
        import io
        run = _run_helpers(ctx)
        try:
            # (A work/ file it cannot read stops it with exit 2, its
            # Error printed first: the step stays quiet, as it was when
            # that refusal was exit 1's message; backlog TJ-0596.)
            with contextlib.redirect_stderr(io.StringIO()):
                dbl = run.double_roc(
                    ctx.root, _accounts_of(ctx, "taxable"), str(ctx.year))
        except SystemExit:
            dbl = []
        if dbl:
            return Result("roc-entered", "attention",
                          f"{len(dbl)} ROC entered twice — {dbl[0]}"
                          + (" ..." if len(dbl) > 1 else "")
                          + f" ({detail})")
    return Result("roc-entered", "manual", detail)


def d_inputs_committed(ctx: Ctx) -> Result:
    if not _is_git_repo(ctx.root):
        # `git status` fails outside a repository: the fix is `git
        # init`, in the folder holding the year folders when there are
        # several (one repository for them and the shared inputs/), the
        # detail the whole fix (backlog TJ-0102).
        top = _PL.multi_root(ctx.root)
        init = ("git init" if top is None else
                f"git init {_PL.shown(top, ctx.root.resolve())}")
        return Result("inputs-committed", "attention",
                      f"not a git repository — `{init}`"
                      + (" (the folder above)" if top is not None else "")
                      + ", then commit", cmd="-")
    paths = ["inputs", "taxjson.toml", "ticker.map", "tobase.map"]
    paths = [p for p in paths if (ctx.root / p).exists()]
    if _PL.shared_tobase(ctx.root) and _PL.tobase_map_path(ctx.root).exists():
        # The tobase.map every year shares, beside the year folders.
        import os as _os
        paths.append(_os.path.relpath(_PL.tobase_map_path(ctx.root),
                                      ctx.root.resolve()))
    refused = _git_refusal(ctx.root)
    if refused:
        return Result("inputs-committed", "blocked", refused)
    if _PL.shared_inputs(ctx.root):
        # The exports every year shares (lib/project_layout): git takes
        # a path beside the year folder in the same repository; a
        # repository of the year folder alone does not hold them.
        import os as _os
        shared = _PL.inputs_dir(ctx.root)
        code, top = _git(shared, "rev-parse", "--show-toplevel")
        code2, here = _git(ctx.root, "rev-parse", "--show-toplevel")
        if code or code2 or top.strip() != here.strip():
            return Result("inputs-committed", "attention",
                          f"{_PL.shown(shared, ctx.root)}/ is not in this "
                          f"project's git repository — keep the year "
                          f"folders and the shared inputs/ in one "
                          f"repository (`git init` in the folder above)")
        paths += [_os.path.relpath(shared, ctx.root)]
        if _PL.slips_dir(ctx.root).exists() and "inputs" not in paths:
            paths.append("inputs")
    code, out = _git_status(ctx.root, *paths)
    dirty = [ln for ln in out.splitlines() if ln.strip()]
    if code != 0:
        return Result("inputs-committed", "attention", "git status failed")
    if dirty:
        return Result("inputs-committed", "todo",
                      f"{len(dirty)} uncommitted change(s) under inputs/config")
    return Result("inputs-committed", "done", "clean")


def _run_clean_inputs(ctx: Ctx) -> Tuple[bool, List[RunProblem]]:
    """(whether the books are stale, run-clean's problems saying why): the
    last full run's record's answer (`record_problems`) for the project's
    year: a lock of that year or a later one closed from these books since
    is no change, as the refusals read it (`read_upto`; a US project's lock
    is an input: the views' banner and `books_state` named it until the
    next run, backlog TJ-4377). Books another taxjson built are judged
    only when the caller handed in the running code's fingerprint."""
    return record_problems(ctx.root, ctx.cfg, read_upto=ctx.year or None,
                           package_fingerprint=ctx.package_fingerprint)


def record_problems(root: Path, cfg: Dict[str, Any], *, read_upto: Optional[int] = None,
                    unread: Tuple[str, ...] = (),
                    package_fingerprint: Optional[Callable[[], str]] = None
                    ) -> Tuple[bool, List[RunProblem]]:
    """(whether the books are stale, the problems saying why) by what the
    last FULL run was built from (content, not mtimes): the record's answer,
    one function for run-clean (`_run_clean_inputs`) and the refusals' check
    (cli/books_checks `_books_older_than_inputs`), so each kind has one
    maker and one fact one answer on both paths (backlog TJ-5874, TJ-5896:
    `no-full-run`, `built-by-other-code` and `box18-split` were made on
    each, and inputs that cannot be read were `inputs-unreadable` on one and
    an exception, `unchecked`, on the other).

    A deleted input or a corrected export copied with its old mtime (cp -p,
    rsync -a, unzip) left run-clean done over stale reports (S067-07). The
    inputs that cannot be read (`inputs-unreadable`). After a run that set
    the record aside and did not finish a full run, what changed since it
    and that (backlog TJ-4356: with no record, the times called books a
    scoped run rewrote clean). Books another taxjson built (the record's
    code is not the running taxjson's, `package_fingerprint`'s; None: not
    asked) are stale too: the views showed the old code's figures with no
    word (backlog TJ-5613), and so are books whose T5 box 18 split is
    missing or stale (cg_dividends `split_state`, TJ-5674): a split that is
    no full run's is named in every stale state, beside what else is stale.
    Current books the superficial-loss solver built without converging are
    not stale but are a problem, in the filing commands' words
    (fingerprint_record `solver_not_converged`, TJ-5615). No record at all
    is stale too, in the filing commands' words (they refuse such books):
    the mtimes this fell back to, the project-root inputs `run` reads among
    them (R1-249), called them clean (TJ-5617). `read_upto`, `unread`: as
    `inputs_changed` reads them."""
    from taxjson.lib.cg_dividends import split_state
    try:
        diff = inputs_changed(root, cfg, read_upto=read_upto, unread=unread)
    except (OSError, ValueError) as e:
        return True, [RunProblem("inputs-unreadable", f"the inputs cannot be read: {e}")]
    box18 = split_state(root / "work", cfg)
    split = [RunProblem("box18-split", box18)] if box18 else []
    if diff:
        return True, [changed_problem(diff)] + split
    if diff is None:
        # No full run's record (a `tjs run --account` and a stop at
        # corp-action elections leave none): the split is named beside it too.
        aside = _set_aside_changes(root, cfg, read_upto=read_upto, unread=unread)
        if aside is not None:
            return True, set_aside_problems(aside) + split
        return True, [RunProblem("no-full-run", NO_FULL_RUN_RECORDED)] + split
    if package_fingerprint is not None:
        try:
            other = built_by_other_code(root, package_fingerprint())
        except (OSError, ValueError) as e:
            # Said, not raised: the banner's caller drops every problem
            # on an exception (review of TJ-5613).
            return True, [RunProblem(
                "code-unknown", f"which taxjson built the books in work/ cannot be "
                                f"told: the running taxjson's code cannot be read ({e})")]
        if other:
            return True, [RunProblem("built-by-other-code", BUILT_BY_OTHER_CODE)]
    # The run's T5 box 18 split, which every view reads (TJ-5674): missing
    # or stale, the filing commands refuse these books too.
    if split:
        return True, split
    # Current, but built by a superficial-loss solver that did not
    # converge: not stale (a re-run builds the same), not clean (TJ-5615).
    unconverged = solver_not_converged(root)
    return False, [RunProblem("solver-not-converged", unconverged)] if unconverged else []


class GainsProblems(NamedTuple):
    """`gains_problems`' answer: the problems, `why` (what made them, said
    before a refusal's fix: "" with none, or with only those whose text holds
    their cure, CURE_IN_TEXT), and the accounts `no-gains-file` and
    `no-activity-input` name (`missing`, `no_input`: run-clean's `unreported`
    and `unblended` leave them to those, one problem per fact), and the books
    `unlisted-books` names, by account (`unlisted`: run-clean's
    `orphan-books` leaves those to it)."""
    problems: List[RunProblem]
    why: str
    missing: List[str]
    no_input: List[str]
    unlisted: Dict[str, List[str]]


# Whether a taxable account whose inputs folder holds no CSV at all (a README,
# or nothing: a fresh `tjs init` project's unused `crypto` account) is
# `no-activity-input`, refused by the filing commands as one holding only a
# positions report is (TJ-6002). False leaves it to the run's own warning ("no
# CSVs or .tt files in inputs/crypto; skipping account 'crypto'"), as before; with
# this line go the two tests that pin it (tests/features/run/
# test_the_gains_files_the_filing_commands_read.py: test_an_empty_folder,
# test_a_fresh_projects_unused_crypto_account) and the docs' empty-folder sentences.
EMPTY_TAXABLE_FOLDER_REFUSED = True


def no_activity_input_do(accounts: Sequence[str]) -> str:
    """The cure of `no-activity-input` for `accounts`, in its text and so in
    every refusal's: no run builds books from what their folders hold, so
    each one's export, or its table out of taxjson.toml (TJ-6002)."""
    tables = " or ".join(f"[accounts.{a}]" for a in accounts)
    return (f"save the account's activity export for the year there (one with no rows if it "
            f"had no trades: a header-only export builds its books) or a .tt, or remove "
            f"{tables} from taxjson.toml if you hold none")


# run-clean's next step when its one problem is `no-activity-input`: the
# account's export, never a run (TJ-6002); the problem names the account.
NO_ACTIVITY_INPUT_DO = ("save the account's activity export for the year in its inputs "
                        "folder or a .tt, or remove its [accounts.NAME] table from "
                        "taxjson.toml if you hold none, as the problem says")
# run-clean's next step when its one problem is `unlisted-books`: what the
# problem says first (the books moved out or their export put back), a run
# alone does not cure an account with no export (TJ-6185).
UNLISTED_BOOKS_DO = ("what the problem says of the books no run lists (an account's export "
                     "put back, or the books moved out of work/), then `tjs run`")
# The problems of `gains_problems` whose text holds their cure: a refusal
# names no run for them alone, and run-clean's next step is theirs.
CURE_IN_TEXT = {"no-activity-input": NO_ACTIVITY_INPUT_DO, "unlisted-books": UNLISTED_BOOKS_DO}


def gains_problems(root: Path, cfg: Dict[str, Any], *, skip: Sequence[str] = ()
                   ) -> GainsProblems:
    """The problems of the gains files the filing commands read when the
    last full run's record says the books are current (`record_problems`):
    one maker of each for run-clean (`d_run_clean`, so a view's
    `books_state`) and the refusals (cli/books_checks
    `_refuse_books_older_than_inputs`), one fact one answer:
    - `no-activity-input`: a taxable account with no gains file and no base
      book in work/ whose inputs folder holds no file a run builds books
      from (lib/rename_migration `_has_inputs`, the run's own test: a
      positions report or an empty folder builds none), none of its
      elections pending, its cure in its text (`no_activity_input_do`; an
      empty folder's only when EMPTY_TAXABLE_FOLDER_REFUSED): `tjs sum`
      served the other accounts' figures and the other filing commands asked
      for a run that could not build them, or said nothing (TJ-6002). A full
      run removes such an account's books, a completed run's or a stopped
      one's (pipeline/stage_table `unfinished`, TJ-6038): a base book no
      record names (written by hand, `_hand_built_book`) is not this
      problem but `unlisted-books` unless the last run's list names it; one
      a record names is the account's problem all the same;
    - `no-gains-file`: a taxable account with such inputs and no gains file
      in work/, none of its elections pending, in the words of form-export's
      refusal (cli/file `_require_taxable_books`): `tjs sum` read the other
      accounts' gains as the whole, and it, `tjs list` and `tjs carryover`
      said the books were clean (backlog TJ-6002);
    - `stale-gains`: the file an account files from (report_model
      `resolve_gains_files`) is not the last full run's: a wash file older
      than an input of its pass or not the file that pass wrote (TJ-6000),
      the plain gains file of an account with no wash pass not the file the
      run wrote (TJ-6038; report_model `stale_gains_text`), or an account
      with plain gains only whose wash file the last run wrote (report_model
      `wash_due`: a crypto account's too, TJ-6089; with no record of the
      run, not known: due) and no pending election defers. A view said a wash file's in a line of the resolver's beside a
      document that read clean (TJ-6003);
    - `unlisted-books`: a book in work/ that the last run's list does not
      name as its account's (report_model `unlisted_books`: an older
      taxjson's, one put back by hand; every book with no list at all), of
      an account taxjson.toml names or of any other a reader finds books by
      (`book_names`: one taxjson.toml no longer names, its gains file alone
      too), its cure in its text: a full run of an account with no input
      neither removes nor vouches for it, and the filing commands served it
      as clean books (TJ-6185). A crypto account's plain gains with no list
      are this problem alone, not `stale-gains`;
    - `files-replaced`: any other file of work/ they read, not as the last
      run left it (`_files_replaced`, TJ-6075);
    - `rates-changed`: work/to_base.csv is not the file the last run that
      completed wrote, nor the one its books' records name (report_model
      `rates_replaced`: edited, replaced or removed since, or put back with
      an older record): the books were converted at the rates it held, and
      the views read it again (the FX cash ledger, gains-cra's rates;
      TJ-6184);
    - `rates-not-refreshed`: the last run's refresh of the rates failed and
      it kept an earlier run's file (report_model `rates_not_refreshed`): its
      rates may end before a date the books needed, where the converter
      takes a rate of up to five days before; a run that refreshes them
      cures it (TJ-6184);
    - `rates-not-published` and `rates-not-noon` (`_rates_problems`): rows at
      their currency's last published rate (TJ-6213), or not at the noon rate (TJ-6525).
    `skip`:accounts whose plain gains another problem says (run-clean's
    `unblended`: no wash file); a missing or replaced file is still said.
    A wash file stale only for the books of an account said missing is that
    account's problem, said once. With the record current no `tjs run
    --account` ran since: each `why` is a file of work/ copied over,
    restored or removed by hand."""
    from taxjson.lib.rename_migration import _has_inputs
    from taxjson.lib.report_model import (
        no_stage_writes, resolve_gains_files, stale_gains_text, stale_wash_inputs,
        unlisted_books, unlisted_books_text, wash_due, wash_replaced, wash_written)
    cache = Path(root) / "work"
    configured = typed_accounts((cfg or {}).get("accounts"))
    # Books no run lists (TJ-6185): a run of an account with no input
    # neither removes nor vouches for them, and with no list none is the run's.
    unlisted = unlisted_books(cache, configured)
    no_input: List[str] = []
    missing: List[str] = []
    stale: List[str] = []
    plain: List[str] = []
    said: set = set()           # (names in work/ a problem gives already)
    unknown: List[str] = []     # (of `plain`: crypto, no record of the run)
    replaced: List[Path] = []
    found: Dict[str, Tuple[Any, Optional[Path]]] = {}
    for n, a in configured.items():
        if not a.taxable:
            continue
        found[n] = (a, resolve_gains_files(cache, n, warn_stale=False).get(n))
        if found[n][1] is None and not (cache / f"{n}_pending_elections.json").exists():
            if _has_inputs(root, n):
                missing.append(n)
            elif (not _hand_built_book(cache / f"{n}_base.json")
                  and (EMPTY_TAXABLE_FOLDER_REFUSED or _holds_a_csv(root, n))):
                no_input.append(n)
    gone = tuple(f"{m}_" for m in missing)
    for n, (a, p) in found.items():
        washed = p is not None and p.name.endswith("_gains_wash.json")
        said |= {f"{n}_gains.json", f"{n}_gains_wash.json"}
        if p is None or (washed and missing and not wash_replaced(p) and all(
                f.startswith(gone) for f in stale_wash_inputs(p))):
            continue
        if washed and p.name in unlisted.get(n, ()) and no_stage_writes(cache, n, p.name):
            continue        # a wash file no stage writes: unlisted-books' alone
        if why := stale_gains_text(p):
            said |= set(stale_wash_inputs(p)) if washed else set()
            stale.append(f"{n} ({why})")
            # (a plain file is stale only when it is not the run's)
            if not washed or wash_replaced(p):
                replaced.append(p)
        elif (not washed and n not in skip and wash_due(cache, n, bool(a.crypto))
              and not (cache / f"{n}_pending_elections.json").exists()):
            if a.crypto and wash_written(cache, n) is None:
                if n in unlisted:
                    continue        # no list: its books are unlisted-books' alone
                unknown.append(n)
            plain.append(n)
    probs: List[RunProblem] = []
    if no_input:
        folders = ", ".join(_PL.shown(_PL.inputs_dir(root) / n, root) for n in no_input)
        probs.append(RunProblem("no-activity-input",
                                f"no activity export or .tt for taxable account(s) "
                                f"{', '.join(no_input)} in {folders} (a positions report or "
                                f"an empty folder builds no books): "
                                f"{no_activity_input_do(no_input)}"))
    if missing:
        probs.append(RunProblem("no-gains-file",
                                f"no gains file for taxable account(s) {', '.join(missing)} — "
                                f"the last `tjs run` did not build them (did it fail?)"))
    if stale or plain:
        probs.append(RunProblem("stale-gains",
                                f"the wash-adjusted gains of {'; '.join(sorted(stale) + sorted(plain))}"
                                f" are not the last full run's"))
    if unlisted:
        probs.append(RunProblem("unlisted-books",
                                unlisted_books_text(root, unlisted, configured)))
    probs += _files_replaced(cache, said, [*missing, *no_input, *unlisted])
    rate_probs, rate_why = _rates_problems(cache, settings_of(cfg), (cfg or {}).get("accounts"))
    probs += rate_probs
    kind =("A wash file" if all(p.name.endswith("_gains_wash.json") for p in replaced)
            else "A gains file")
    why = ((f"{kind} in work/ was copied over or restored since the run wrote it. "
            if replaced else "")
           + ("A book in work/ that the wash pass read was copied over, restored or removed "
              "since the run wrote it. " if len(stale) > len(replaced) else "")
           + ("A wash file in work/ was removed since the run wrote it. "
              if len(plain) > len(unknown) else "")
           + (f"The last run's record of what it wrote (work/.deps/run.json) is missing or "
              f"cannot be read: whether it wrote wash-adjusted gains for {', '.join(unknown)} "
              f"is not known. " if unknown else "")
           + ("Figures without those accounts' gains would leave them out. " if missing
              else "")
           + rate_why)
    return GainsProblems(probs, why, missing, no_input, unlisted)


def _files_replaced(cache: Path, said: Collection[str], accounts: Iterable[str]
                    ) -> List[RunProblem]:
    """`gains_problems`' problem of the other files of work/ that are not as
    the last run left them (`files-replaced`: report_model `replaced_files`),
    but for `said`, the names its other problems give, and the books of
    `accounts`, whose problem is another (none built, or none listed): a
    crypto account's base book, which no wash file's record names, the native
    books, a registered account's gains, the captured warnings (TJ-6075)."""
    from taxjson.lib.cg_dividends import NATIVE_SUFFIXES
    from taxjson.lib.report_model import replaced_files
    theirs = {f"{n}{s}" for n in accounts for s in ("_base.json", *NATIVE_SUFFIXES, "_raw_gains.json")}
    other = replaced_files(cache, {*said, *theirs})
    one = len(other) == 1
    return [RunProblem("files-replaced",
                       f"{', '.join(f'work/{f}' for f in other)} {'is' if one else 'are'} not as "
                       f"the last `tjs run` left {'it' if one else 'them'} (replaced, restored or "
                       f"removed since)")] if other else []


def _rates_problems(cache: Path, settings: Settings, accounts: Any = None
                    ) -> Tuple[List[RunProblem], str]:
    """`gains_problems`' problems of work/to_base.csv, the rates the books
    were converted at, and what each adds to the refusal's why:
    `rates-changed` (report_model `rates_replaced`), `rates-not-refreshed`
    (`rates_not_refreshed`, TJ-6184) and `rates-not-published`, one per
    currency (`rates_after_published`: rows dated after its last published
    rate, converted at it, whose figures land in the project's year or
    before; the run's warning says the same line, TJ-6213), none of a
    sheltered account's (`accounts`, report_model `sheltered_books`: in no
    filed figure, the run says them); `rates-not-noon` in the same scope
    (`rates_without_noon`, TJ-6525)."""
    from taxjson.lib.report_model import (
        RATES_KEPT, RATES_REPLACED, rates_after_published, rates_after_published_text,
        rates_not_noon_text, rates_not_refreshed, rates_replaced, rates_without_noon,
        sheltered_books)
    probs: List[RunProblem] = []
    if (rates := rates_replaced(cache)):
        probs.append(RunProblem("rates-changed", f"work/to_base.csv {RATES_REPLACED}"))
    if (kept := rates_not_refreshed(cache)):
        probs.append(RunProblem("rates-not-refreshed", f"work/to_base.csv {RATES_KEPT}"))
    aside = sheltered_books(accounts)
    late = rates_after_published(cache, settings, sheltered=aside)
    probs += [RunProblem("rates-not-published", rates_after_published_text(*c)) for c in late]
    noon = rates_without_noon(cache, settings, sheltered=aside)
    probs += [RunProblem("rates-not-noon", rates_not_noon_text(*c)) for c in noon]
    return probs, (
        ("The rates file was edited, replaced or removed since the run wrote it. "
         if rates else "")
        + ("Run it online, so that it refreshes the rates. " if kept else "")
        + ("A row of the books is dated after the last rate published for it: once the "
           "source publishes the day's rate (the Bank of Canada about 16:30 Toronto time), a "
           "run online converts the row at it. " if late else "")
        + ("Run it online: once it has the Bank of Canada's noon rates (the rates before March "
           "2017), it converts those rows at them. " if noon else ""))


def _hand_built_book(p: Path) -> bool:
    """`p` a book no record of taxjson's names (lib/records: written by hand,
    or by a taxjson from before the records): one a run left, completed or
    stopped, has one, and a full run removes it for an account with no
    input (TJ-6038)."""
    from taxjson.lib.records import read_record
    return p.is_file() and read_record(p) is None


def _holds_a_csv(root: Path, account: str) -> bool:
    """The account's inputs folder holds a .csv the run would look at (a
    positions report, when it builds no books from it), not a README or
    nothing (EMPTY_TAXABLE_FOLDER_REFUSED)."""
    folder = _PL.inputs_dir(Path(root)) / account
    try:
        return any(p.suffix.lower() == ".csv" and p.is_file() and not _PL.input_file_skipped(p)
                   for p in folder.iterdir())
    except OSError:
        return False


# run-clean's next step when its one problem is books the superficial-loss
# solver built without converging: a run does not change them (TJ-5615).
SOLVER_NOT_CONVERGED_DO = ("report it with a made-up reproduction "
                           "(docs/troubleshooting.md, \"the superficial-loss solver "
                           "did not converge\"): a `tjs run` of the same inputs "
                           "builds the same books")


def _run_clean_next(problems: Sequence[str]) -> Dict[str, str]:
    """run-clean's Next line (the Result's cmd and do) before the other
    findings' own: SOLVER_NOT_CONVERGED_DO when the solver's verdict is its
    one problem, the account's export when its folder builds no books
    (NO_ACTIVITY_INPUT_DO: no run cures it, TJ-6002), or books no run lists
    (UNLISTED_BOOKS_DO, TJ-6185): CURE_IN_TEXT, each one's cure in its order
    when every problem is one of those (the one ending in the run last); else
    {} (the step's `tjs run`)."""
    if kinds(problems) == ["solver-not-converged"]:
        return {"cmd": "-", "do": SOLVER_NOT_CONVERGED_DO}
    if problems and all(k in CURE_IN_TEXT for k in kinds(problems)):
        return {"cmd": "-", "do": "; ".join(do for k, do in CURE_IN_TEXT.items()
                                            if k in kinds(problems))}
    return {}


def _cash_id_conflicts(ctx: Ctx) -> List[str]:
    """The run step's problems for a broker's id that two exports hold
    on a cash event with different content (lib/cash_events
    `id_conflicts`: the run's ATTENTION, the cash commands' refusal;
    backlog TJ-5034, TJ-5221). None where the parse's sidecars cannot be
    read (books older than the inputs: said by this step)."""
    from taxjson.lib import cash_events as CE
    try:
        return CE.id_conflicts(ctx.root, ctx.cfg, ctx.settings.country, ctx.cache)
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return []


def _year_end_inexact(sums: List[Path]) -> List[str]:
    """The run step's problem for the year-end positions the engine could
    not read exactly on the project's tax_date (the ATTENTION lines in
    the reports' DIAGNOSTICS, lib/stage_msg.YEAR_END_INEXACT; TJ-4984)."""
    from taxjson.lib.stage_msg import YEAR_END_INEXACT
    said: set[str] = set()
    for s in sums:
        try:
            said.update(ln.strip()[len(YEAR_END_INEXACT):]
                        for ln in s.read_text(encoding="utf-8", errors="replace").splitlines()
                        if ln.strip().startswith(YEAR_END_INEXACT))
        except OSError:
            continue
    if not said:
        return []
    return [f"{len(said)} year-end position(s) not exact on the project's "
            f"tax_date ({'; '.join(sorted(said))}) — check each against the "
            f"broker's December 31 statement (`run --strict` stops on them)"]


def _undated_listing(cache: Path) -> List[str]:
    """The run step's problem for the cost rows on a listing no dated row
    of their statement shows held, the account's exports naming another
    (the run's ATTENTION lines, lib/stage_msg.UNDATED_LISTING_GAIN, in
    each account's work/<account>_listing_evidence.diag, which `tjs run
    --account` writes too; TJ-5011, TJ-5201, TJ-5202): each row as its
    line's first sentence names it."""
    from taxjson.lib.stage_msg import UNDATED_LISTING_GAIN
    said: List[str] = []
    for p in sorted(cache.glob("*_listing_evidence.diag")):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            if ln.startswith(UNDATED_LISTING_GAIN):
                head = ln[len(UNDATED_LISTING_GAIN):].split("). The books ")[0] + ")"
                if head not in said:
                    said.append(head)
    if not said:
        return []
    return [f"{len(said)} cost row(s) on a listing no dated row shows held, "
            f"where the account's exports name another ({'; '.join(said)}) "
            f"— see the Warning of `tjs run` (`run --strict` stops on them)"]


@dataclass
class _SumReading:
    """What run-clean reads in the reports/*.sum (`_read_sums`)."""
    errors: Dict[str, int] = field(default_factory=dict)
    unbooked: Dict[str, int] = field(default_factory=dict)
    empty_parse: List[str] = field(default_factory=list)
    unreadable: List[str] = field(default_factory=list)
    no_verdict: List[str] = field(default_factory=list)


def _read_sums(sums: List[Path]) -> _SumReading:
    """Each report's validation errors, UNBOOKED rows and exports that
    parsed to nothing, per account (<acct>.sum and <acct>_wash.sum carry
    the SAME account's diagnostics: one error was counted twice, R1-252),
    by the lines' one definition (lib/sum_lines). A report that cannot be
    read (S067-04), or holds no validation verdict (a stage's line
    reworded, a run that wrote none), has a count that is unknown, not 0."""
    from taxjson.lib.sum_lines import empty_exports, validation_errors
    got = _SumReading()
    for s in sums:
        try:
            text = s.read_text(encoding="utf-8", errors="replace")
        except OSError:
            got.unreadable.append(f"reports/{s.name}")
            continue
        acct = s.stem[:-len("_wash")] if s.stem.endswith("_wash") else s.stem
        n = validation_errors(text)
        if n is None:
            got.no_verdict.append(f"reports/{s.name}")
        elif n:
            got.errors[acct] = max(got.errors.get(acct, 0), n)
        # A non-empty export that parsed to nothing dropped a whole file
        # from the books (R1-247).
        got.empty_parse += [f for f in empty_exports(text) if f not in got.empty_parse]
        # Rows the parsers (or the crypto-sends stage) know are tax events
        # but could not book: the gate `run --strict` applies (A2-0357,
        # A2-0362), one per row however many lines name its key (TJ-5663).
        n_unb = count_unbooked(text.splitlines())
        if n_unb:
            got.unbooked[acct] = max(got.unbooked.get(acct, 0), n_unb)
    return got


def _run_clean_report_problems(ctx: Ctx, read: _SumReading, unreadable: List[str], errors: int,
                               unbooked: Dict[str, int], pend: bool,
                               stale: bool) -> List[RunProblem]:
    """run-clean's problems of the reports the last run wrote (`_read_sums`'
    `read`): unreadable, with no verdict, with validation errors or
    UNBOOKED events; pending elections; books of an account no longer
    configured, but those `unlisted-books` says when the books are judged
    (not `stale`: `gains_problems`, one problem per fact, TJ-6185). Each of
    its kind (TJ-5853)."""
    problems: List[RunProblem] = []
    if unreadable:
        problems.append(RunProblem("report-unreadable",
                                   f"cannot read {', '.join(unreadable)} — its "
                                   f"validation errors are unknown"))
    if read.no_verdict:
        problems.append(RunProblem(
            "no-verdict", f"no validation verdict in {', '.join(read.no_verdict)} — its "
                          f"validation errors are unknown"))
    if errors:
        problems.append(RunProblem("validation-errors",
                                   f"{errors} validation error(s) in reports/*.sum"))
    if unbooked:
        problems.append(RunProblem(
            "unbooked",
            f"{sum(unbooked.values())} UNBOOKED event(s) in "
            f"{', '.join(f'reports/{a}.sum' for a in sorted(unbooked))} — "
            f"rows the run could not book are not in the books "
            f"(`run --strict` refuses them)"))
    if pend:
        problems.append(RunProblem("pending-elections",
                                   "pending elections (`tjs elections --pending`)"))
    orphans = orphan_work_accounts(ctx.root, ctx.accounts)
    if orphans and not stale:
        from taxjson.lib.report_model import unlisted_books
        said = unlisted_books(ctx.cache, ctx.accounts)
        orphans = [a for a in orphans if a not in said]
    if orphans:
        problems.append(RunProblem(
            "orphan-books",
            f"work/ carries books of account(s) not in taxjson.toml: "
            f"{', '.join(orphans)} — every total counts them again; "
            f"delete work/<name>_* and reports/<name>* (a renamed "
            f"account) or restore the account"))
    return problems


def _tt_line_problems(ctx: Ctx) -> List[RunProblem]:
    """run-clean's problems of the .tt lines the run passed on as written
    and `run --strict` stops on, read from the .tt stage's .diag: a total
    that is not its qty x price +/- fee (lib/tt_totals; QA F2), and a
    trade under 1e-9 units a person wrote, booked as written in Canada,
    left out of the US lots (lib/tt_dust; backlog TJ-6007: the lines `tjs
    crypto-sends` writes are not counted, as --strict passes them)."""
    from taxjson.lib.tt_dust import hand_line_fix, project_dust
    from taxjson.lib.tt_totals import project_mismatches
    out: List[RunProblem] = []
    tt_off = [f"inputs/{a}/{tt}:{m.where.rsplit(':', 1)[-1]}"
              for a, tt, m in project_mismatches(ctx.root, ctx.accounts)]
    if tt_off:
        out.append(RunProblem(
            "tt-total",
            f"{len(tt_off)} .tt line(s) whose total is not qty x price "
            f"+/- fee, booked as written: {', '.join(tt_off[:5])}"
            + (f" +{len(tt_off) - 5} more" if len(tt_off) > 5 else "")
            + " — fix the total or put the difference in the fee column"))
    dust = [f"inputs/{a}/{tt}:{n}" for a, tt, n in project_dust(ctx.root, ctx.accounts)]
    if dust:
        out.append(RunProblem(
            "tt-dust",
            f"{len(dust)} .tt trade(s) under 1e-09 units: {', '.join(dust[:5])}"
            + (f" +{len(dust) - 5} more" if len(dust) > 5 else "")
            + f" — {hand_line_fix(ctx.settings.country)}"))
    return out


def _run_clean_books(ctx: Ctx, stale: bool) -> List[RunProblem]:
    """run-clean's problems of the accounts' books (`d_run_clean`), one per
    fact: an account with inputs and no report (`unreported`), taxable
    equity accounts the pass across accounts did not build (`unblended`),
    and, when the record says the books are current (not `stale`), the
    gains files the filing commands read, as their refusals say them
    (`gains_problems`). A taxable account whose gains files are gone is
    `no-gains-file` alone, one with nothing a run builds books from
    `no-activity-input` alone (TJ-6002): neither `unreported` nor
    `unblended`. A registered account's `unreported` counts any export, a
    positions report too, as before."""
    # Two or more taxable equity accounts are filed on ONE blended
    # (s.47 ACB / cross-account wash) pass. `run --account` and a run
    # stopped at pending elections skip it, and with no wash files at
    # all every filing view read the per-account books as Schedule 3
    # figures in silence (S004-07).
    equity = _accounts_of(ctx, "taxable")
    unblended: List[str] = []
    if len(equity) >= 2:
        unblended = [n for n in equity
                     if (ctx.reports / f"{n}.sum").is_file()
                     and not (ctx.cache / f"{n}_gains_wash.json").is_file()]
    # The gains files the filing commands read: as the refusals, after the record.
    gains = (gains_problems(ctx.root, ctx.cfg, skip=unblended) if not stale
             else GainsProblems([], "", [], [], {}))
    unblended = [n for n in unblended if n not in gains.missing]
    problems: List[RunProblem] = []
    # Every configured account with inputs must have its report: a run
    # that died on one account, or a single `run --account X`, left the
    # others without books while this step said done (S018-02).
    # (a registered account with a positions report only too, as ever: its
    # activity can deny a taxable account's loss; a taxable one with no run
    # input is `no-activity-input` alone)
    unreported = [n for n in ctx.accounts
                  if n not in gains.missing and n not in gains.no_input
                  and _data_files(_PL.inputs_dir(ctx.root) / n)
                  and not (ctx.reports / f"{n}.sum").is_file()]
    if unreported:
        problems.append(RunProblem(
            "unreported", f"no reports/<account>.sum for {', '.join(unreported)} "
                          f"— the last run did not finish them (run `tjs run` "
                          f"with no --account)"))
    if unblended:
        # US basis is never blended: the missing pass is the
        # cross-account §1091 wash pass (A2-1262).
        if is_us(ctx.settings.country):
            _pass, _books = ("cross-account wash-sale (§1091) pass",
                             "per-account books with no cross-account "
                             "wash sales")
        else:
            _pass, _books = ("blended (s.47) pass",
                             "unblended per-account books")
        problems.append(RunProblem(
            "unblended",
            f"no {_pass} for {', '.join(unblended)} — "
            f"the last run was per-account (`run --account`) or "
            f"stopped at pending elections, so the filing figures "
            f"are {_books} (run `tjs run` "
            f"with no --account)"))
    return problems + gains.problems


def d_run_clean(ctx: Ctx) -> Result:
    sums = sorted(ctx.reports.glob("*.sum")) if ctx.reports.is_dir() else []
    if not sums:
        # It judged nothing: no list of problems, not an empty one ("none
        # found"; backlog TJ-5890). The views say these books' state their
        # own way (cli/books_checks `_no_reports_problems`).
        return Result("run-clean", "blocked", "no reports — run `tjs run`", problems=None)
    read = _read_sums(sums)
    per_account, unbooked, empty_parse, unreadable = (
        read.errors, read.unbooked, read.empty_parse, read.unreadable)
    errors = sum(per_account.values())
    pend = [p for p in ctx.cache.glob("*pending_elections.json")
            if p.is_file() and p.stat().st_size > 2]
    # A dangling reports/*.sum symlink is already in `unreadable`; its
    # stat must not take the step down (A2-1148).
    _mtimes = []
    for s in sums:
        try:
            _mtimes.append(s.stat().st_mtime)
        except OSError:
            if f"reports/{s.name}" not in unreadable:
                unreadable.append(f"reports/{s.name}")
    oldest_report = min(_mtimes) if _mtimes else 0.0
    # Each problem of its kind (lib/run_problems KINDS: what reads a
    # problem reads its kind, never its words; TJ-5853).
    stale, changed = _run_clean_inputs(ctx)
    problems = _run_clean_report_problems(ctx, read, unreadable, errors, unbooked, bool(pend),
                                          stale)
    problems += changed
    problems += [RunProblem("year-end-inexact", p) for p in _year_end_inexact(sums)]
    problems += [RunProblem("cash-id-conflict", p) for p in _cash_id_conflicts(ctx)]
    problems += [RunProblem("undated-listing", p) for p in _undated_listing(ctx.cache)]
    # One export (or broker account) in two accounts: every row of it is
    # booked in both, and every figure counts it twice. The run warned
    # and this step said done (backlog TJ-0478). First: it moves every
    # total. The fix before the names, so the summary's `! ` line (cut
    # at ACT_WIDTH) keeps it.
    twice = recorded_booked_twice(ctx.root)
    if twice:
        problems.insert(0, RunProblem("booked-twice",
                                      "booked twice: keep each export in one "
                                      "inputs/<account>/ folder, then `tjs run` ("
                                      + "; ".join(twice) + ": every row in two "
                                      "accounts' books)"))
    # The run that would rebuild them stops on a .tt line: that line
    # first, and the Next line on it — `tjs run` again only repeated the
    # refusal (backlog TJ-0032). Read only when the inputs changed (every
    # report command's banner reads this step).
    refused = ""
    if stale and _tt_files(ctx):
        try:
            refused = _tt_refusal(ctx)[0]
        except Exception:                               # noqa: BLE001
            refused = ""        # (the tt-lines step says what is wrong)
    if refused:
        problems.insert(0, RunProblem("tt-refused", refused))
    problems += _run_clean_books(ctx, stale)
    empty_only = False
    if empty_parse:
        empty_only = not problems
        problems.append(RunProblem("empty-parse",
                                   f"{', '.join(empty_parse)} parsed to 0 "
                                   f"transactions (its rows are not in the books)"))
    # An unconverted spreadsheet is never read; `tjs run` refuses
    # it (R1-248) — the checklist must not call that run clean.
    sheets = []
    for n in ctx.accounts:
        folder = _PL.inputs_dir(ctx.root) / n
        if not folder.is_dir():
            continue
        stems = {p.stem.lower() for p in _data_files(folder)}
        sheets += [f"inputs/{n}/{p.name}" for p in sorted(folder.iterdir())
                   if p.is_file() and not _skipped_input_name(p.name)
                   and p.suffix.lower() in SPREADSHEET_SUFFIXES
                   and p.stem.lower() not in stems]
    if sheets:
        problems.append(RunProblem("unread-spreadsheet",
                                   "unread spreadsheet(s) " + ", ".join(sheets)
                                   + " — convert to CSV (taxjson-xlsx-to-csv)"))
    problems += _tt_line_problems(ctx)
    if problems:
        extra: Dict[str, str] = _run_clean_next(problems)
        if refused:
            extra = {"cmd": "tjs check-tt", "do": TT_REFUSED_DO}
        elif twice:
            extra = {"cmd": "-", "do": BOOKED_TWICE_DO}
        elif empty_only and len(problems) == 1:
            # A re-run alone reads the same file the same way: the fix
            # is the file (backlog TJ-0483). A header-only export is no
            # longer a finding (taxjson_brokerage._header_only).
            _in = (_PL.shown(_PL.inputs_dir(ctx.root), ctx.root)
                   if _PL.shared_inputs(ctx.root) else "inputs")
            extra = {"cmd": "-", "do": EMPTY_PARSE_DO.replace(
                "inputs/", f"{_in}/")}
        return Result("run-clean", "attention", "; ".join(problems),
                      problems=list(problems), **extra)
    stamp = datetime.fromtimestamp(oldest_report).strftime("%Y-%m-%d %H:%M")
    return Result("run-clean", "done", f"last run {stamp}, no validation errors")


# The record's format: 2 = taxjson.toml by the settings `run` reads, the
# root maps of PROJECT_ROOT_MAPS, elections.json / sends.json. A record
# without it (1) was written by an older taxjson and is compared the
# old way until the next full run rewrites it.
FINGERPRINT_VERSION = 2
# Project-root maps `tjs run` reads (pipeline/config._PROJECT_ROOT_INPUTS
# is the same list; a test keeps the two equal — A2-0363, A2-1158).
PROJECT_ROOT_MAPS = ("ticker.map", "tobase.map")
# phantoms.json is the old name of missing_history.json (neither is read
# since v0.27.0): a record an older taxjson wrote keys it by the new name
# (_canon_fingerprint).
_LEGACY_INPUT_NAMES = {"phantoms.json": "missing_history.json"}
_ROOT_INPUTS = ("taxjson.toml",) + PROJECT_ROOT_MAPS
_LEGACY_ROOT_INPUTS = ("taxjson.toml", "ticker.map", "distributions.map",
                       "phantoms.json", "missing_history.json",
                       "ticker_extraction_overrides.txt")
# Per-account files `run` reads besides the activity files: the
# corp-action elections (A2-0124, A2-0126) and a crypto account's send
# decisions, which regenerate crypto_sends.tt (A2-0358). (A filed year's
# frozen copy may hold the elections as manifest.json, their name before
# v3.0.0: _input_paths reads the one project_layout.elections_file names.)
_ACCOUNT_SIDECARS = (_PL.ELECTIONS, "sends.json")
_ELECTIONS_NAMES = (_PL.ELECTIONS, _PL.OLD_ELECTIONS)
# taxjson.toml content no `tjs run` stage reads — planning tables,
# the estimate's province, handoff's prior-year path, `sanity`'s
# holdings files and `fetch`'s broker keys. An edit to them (or to a
# comment) does not make the books stale (A2-0681, A2-1157).
# [[capital_gains_dividends]] is not one: the run splits it into each
# account's .sum and report (the stage table's box18 row, TJ-5651).
_PLANNING_TABLES = ("instalments", "estimate", "carryover")
_PLANNING_SETTINGS = ("province", "prior_year_record", "holdings_dir",
                      "exports_dir",
                      # Where the exports are: each file is
                      # fingerprinted by content under the same key
                      # (inputs/<account>/...) shared or the project's
                      # own, so close-year's freeze (the shared files
                      # copied in) is not a change.
                      "inputs_dir",
                      # Where the shared tobase.map is: its content is
                      # fingerprinted itself (_input_paths), so the year
                      # that starts reading an identical shared copy
                      # (`tjs migrate`) is not stale.
                      "tobase_map",
                      # `tjs technicals`' and `tjs stress`' benchmark: a
                      # view's, read by no stage and no figure (TJ-4975).
                      "benchmark",
                      # The command logs kept (lib/command_log): read by
                      # no stage, no figure and no check (TJ-5366).
                      "log_keep",
                      # The LEAPS views' cut-off (`tjs leaps`, `tjs
                      # leaps-sum`: cli/common `_leaps_months`): read by
                      # no stage, no figure and no check; the run's
                      # long-option report is of every tenor (TJ-4983).
                      "leaps_months")
_PLANNING_ACCOUNT_KEYS = ("holdings", "brokerage", "account", "query_id",
                          "broker_accounts",
                          # Read by `tjs t1135` only, not by the run.
                          "custodian_country")


def _skipped_input_name(name: str) -> bool:
    """Hidden files and Office lock files ('~$x.csv', written while a
    file is open in Excel) are never inputs — `run` skips them too
    (A2-1145, A2-1166)."""
    return name.startswith((".", "~$"))


def _skipped_input(p: Path) -> bool:
    """A file `run` never reads: hidden, an Office lock file, or the
    copy `tjs redact FILE` wrote beside its export (backlog
    TJ-0476)."""
    return (_skipped_input_name(p.name)
            or _PL.redacted_copy_beside_exports(p))


def _input_paths(root: Path, cfg: Dict[str, Any]) -> List[Path]:
    """Every file `tjs run` reads to build the books: the project-
    root config and maps, and each configured account's activity files,
    generic-mapping sidecars (inputs/<acct>/*.toml), its elections
    manifest and its crypto send decisions (from the shared inputs/ when
    `inputs_dir` names one — lib/project_layout)."""
    out = [p for p in (_PL.project_map_path(root, n) for n in _ROOT_INPUTS)
           if p.is_file()]
    for n in sorted((cfg.get("accounts") or {})):
        folder = _PL.inputs_dir(root) / n
        if not folder.is_dir():
            continue
        elections = _PL.elections_file(folder, root)
        files = sorted(p for p in folder.iterdir()
                       if p.is_file() and _account_input(p, elections))
        out += files
        out += _layouts_read(root, files)
    return out


def _account_input(p: Path, elections: Path) -> bool:
    """A file of an account's inputs folder is one `_input_paths` names (it
    is there): an activity file, a mapping sidecar, the send decisions or
    the folder's elections file (`elections`), never one `run` skips."""
    return (not _skipped_input(p)
            and (p.suffix.lower() in (".csv", ".tt", ".toml")
                 or p.name in _ACCOUNT_SIDECARS[1:] or p == elections))


def _is_layout(root: Path, p: Path) -> bool:
    """A generic-importer layout file: in one of the project's layout
    folders (generic.layout_dirs_of: the project's own, the user's, the
    shipped ones)."""
    from taxjson.lib.brokerages.generic import layout_dirs_of
    if p.suffix.lower() != ".toml":
        return False
    return any(p.parent == d or p.parent.resolve() == Path(d).resolve()
               for d in layout_dirs_of(root))


def _layouts_read(root: Path, files: List[Path]) -> List[Path]:
    """The generic-importer layouts the folder's CSVs are read with (the
    project's, the user's and the shipped ones;
    generic.effective_mapping's deps beyond the sidecar and the folder's
    generic.toml): a layout edit changes the
    books as a mapping edit does, so a frozen year hashes them and the
    freeze copies the user's into the project (TJ-2146)."""
    from taxjson.lib.brokerages.generic import effective_mapping
    out: List[Path] = []
    for p in files:
        if p.suffix.lower() != ".csv":
            continue
        try:
            deps = effective_mapping(p, lenient=True, project=root).deps
        except ValueError:
            continue            # the run says why
        out += [d for d in deps[2:] if d.is_file() and d not in out]
    return out


def _run_config_digest(path: Path) -> str:
    """sha256 of the part of taxjson.toml a run reads: the parsed
    document without the planning-only tables and keys, canonically
    serialised (comments and layout do not count). A file that does
    not parse is hashed as bytes — it changed, whatever it says."""
    return _run_config_digest_of(path.read_bytes())


def _run_config_digest_of(raw: bytes) -> str:
    """_run_config_digest of taxjson.toml's bytes `raw`."""
    import hashlib
    doc = _run_config_part(raw)
    if doc is None:
        return hashlib.sha256(raw).hexdigest()
    blob = json.dumps(doc, sort_keys=True, default=str).encode("utf-8")
    return "run-settings:" + hashlib.sha256(blob).hexdigest()


def _run_config_part(raw: bytes) -> Optional[Dict[str, Any]]:
    """The parsed taxjson.toml without the planning-only tables and
    keys (what _run_config_digest hashes); None when it does not
    parse."""
    try:
        doc = parse_toml(decode_toml_bytes(raw))
    except Exception:                                   # noqa: BLE001
        return None
    doc = {k: v for k, v in doc.items() if k not in _PLANNING_TABLES}
    if isinstance(doc.get("settings"), dict):
        doc["settings"] = {k: v for k, v in doc["settings"].items()
                           if k not in _PLANNING_SETTINGS}
    if isinstance(doc.get("accounts"), dict):
        doc["accounts"] = {
            n: ({k: v for k, v in a.items()
                 if k not in _PLANNING_ACCOUNT_KEYS}
                if isinstance(a, dict) else a)
            for n, a in doc["accounts"].items()}
    return doc


def run_config_state(path: Path) -> Optional[Tuple[str, Any]]:
    """(digest, the part a run reads) of a taxjson.toml — the digest
    its fingerprint key holds (_run_config_digest) — or None when it
    cannot be read."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    return _run_config_digest(Path(path)), _run_config_part(raw)


def run_config_keys_changed(before: Any, after: Any) -> List[str]:
    """The run-read keys of taxjson.toml that differ between two
    parsed parts (run_config_state): `settings.<key>`, `accounts.<name>`
    and other tables by name, sorted. ["taxjson.toml"] when either does
    not parse."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return ["taxjson.toml"]
    out: List[str] = []
    for t in sorted(set(before) | set(after)):
        a, b = before.get(t), after.get(t)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            out += [f"{t}.{k}" for k in sorted(set(a) | set(b))
                    if a.get(k) != b.get(k)]
        else:
            out.append(t)
    return out


def _empty_manifest(p: Path) -> bool:
    """The elections manifest the corp stage creates on an account's
    first run ({"elections": {}}) is the same as none."""
    try:
        return json.loads(p.read_text(encoding="utf-8")) == {"elections": {}}
    except (OSError, ValueError):
        return False


# The fingerprint entry of the filed-year locks a US gains run reads
# (not a file: the set of locked years, see _locked_years_entry).
LOCKED_YEARS_KEY = "filed/ (locked years)"


def _lock_paths(root: Path, cfg: Dict[str, Any]) -> Dict[int, Path]:
    """{year: lock} of the locks a US gains run is given (`--locked-year Y
    --locked-record PATH`, one per filed/<year>.json and the
    prior_year_record lock; US-WASH-22); {} for Canada (its gains read no
    lock)."""
    try:
        from taxjson.lib.filed_locks import locked_year_flags
        flags = locked_year_flags(root, settings_of(cfg))
    except Exception:                                   # noqa: BLE001
        return {}
    return {int(y): Path(p) for y, p in zip(flags[1::4], flags[3::4])}


def _locked_years_entry(root: Path, cfg: Dict[str, Any]) -> Optional[str]:
    """The locks a US gains run is given (`_lock_paths`): a new, removed or
    replaced lock moves a wash-sale basis add between years with no input
    file changed (issue #32). The engine reads a lock's year and its rows (a
    sale's own basis add, TJ-0463), so the entry is each year with its
    lock's content hash (`locked-years:2023=<sha256>,2024=<sha256>`). None
    for Canada and for a US project with no lock."""
    import hashlib
    ids = []
    for y, p in sorted(_lock_paths(root, cfg).items()):
        try:
            ids.append(f"{y}={hashlib.sha256(p.read_bytes()).hexdigest()}")
        except OSError:
            ids.append(f"{y}=unreadable")
    return "locked-years:" + ",".join(ids) if ids else None


# The fingerprint entry of the prior year's foreign-cash close, which the
# run's FX-cash report opens from (not a file's hash: the part of the
# prior-year record read, see _prior_fx_cash_entry).
PRIOR_FX_CASH_KEY = "filed/ (prior year's foreign-cash close)"


def _prior_fx_cash_entry(root: Path, cfg: Dict[str, Any]) -> Optional[str]:
    """What the run's FX-cash report (reports/fx_cash.rpt, pipeline/run
    `_write_fx_cash_report`) opens the year from, when the run writes it
    from the ledger v2 ([settings] fx_cash_gains true, fx_cash_ledger
    "v2"): the prior year's close in the prior-year record (filed/<year-1>
    .json, or the record [settings] prior_year_record names; pipeline/run
    `_fx_cash_carry`). No stage reads that record in a Canadian project
    and `prior_year_record` is a planning setting, so the prior year
    closed again with another cash close (or the setting pointed at
    another record) left the report with the old openings while `tjs
    fx-cash --ledger v2` showed the new ones, the run called clean.

    The entry is the hash of the two parts the carry reads, the record's
    `fx_cash_v2` and its `country` (a re-close that moves neither is no
    change); of the bytes for a record that does not read as a JSON
    object. None when the report is off or not the v2 ledger's, the year
    is unset, or there is no record or no close in it (a year closed
    under the default ledger carries nothing): a record or a close that
    appears later adds the entry, one that goes removes it."""
    import hashlib
    from taxjson.lib.filed_locks import PriorRecordError, prior_record_setting
    settings = settings_of(cfg)
    # (the ledger word as pipeline/run `_fx_cash_ledger_choice` reads it)
    if not settings.fx_cash_gains or str(
            settings.fx_cash_ledger or "v1").strip().lower() != "v2":
        return None
    try:
        year = int(settings.year or 0)
        p = prior_record_setting(root, settings)
    except (PriorRecordError, TypeError, ValueError):
        return None                 # (the run refuses such a setting itself)
    if not year:
        return None
    p = Path(p) if p is not None else Path(root) / "filed" / f"{year - 1}.json"
    try:
        raw = p.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return "prior-fx-cash:unreadable"
    try:
        rec = json.loads(raw.decode("utf-8"))
    except ValueError:
        rec = None
    if not isinstance(rec, dict):
        return "prior-fx-cash:not-a-record:" + hashlib.sha256(raw).hexdigest()
    if rec.get("fx_cash_v2") is None:
        return None
    blob = json.dumps({"country": rec.get("country"), "fx_cash_v2": rec["fx_cash_v2"]},
                      sort_keys=True, default=str).encode("utf-8")
    return "prior-fx-cash:" + hashlib.sha256(blob).hexdigest()


def input_fingerprint(root: Path, cfg: Dict[str, Any]) -> Dict[str, str]:
    """{project-relative path: sha256} of every run input, plus the
    locked years a US gains run reads (LOCKED_YEARS_KEY) and the prior
    year's foreign-cash close the run's FX-cash report opens from
    (PRIOR_FX_CASH_KEY)."""
    out: Dict[str, str] = {}
    locked = _locked_years_entry(root, cfg)
    if locked:
        out[LOCKED_YEARS_KEY] = locked
    prior_cash = _prior_fx_cash_entry(root, cfg)
    if prior_cash:
        out[PRIOR_FX_CASH_KEY] = prior_cash
    for p in _input_paths(root, cfg):
        digest = _input_digest(root, p)
        if digest is not None:
            out[_fp_key(root, p)] = digest
    return out


def _input_digest(root: Path, p: Path) -> Optional[str]:
    """The digest input_fingerprint records for the run input `p`: None for
    none (no file, one that cannot be read, the empty elections file the
    corp stage once created)."""
    import hashlib
    if p.name in _ELECTIONS_NAMES and _empty_manifest(p):
        return None
    try:
        return (_run_config_digest(p) if p.parent == root and p.name == "taxjson.toml"
                else hashlib.sha256(p.read_bytes()).hexdigest())
    except OSError:
        return None


def started_fingerprint(root: Path, cfg: Dict[str, Any], config_read: Optional[bytes]
                        ) -> Tuple[Dict[str, str], Any, Optional[str]]:
    """(the inputs' fingerprint, taxjson.toml's run-read part, the sha256 of
    its bytes) as a full run starts, before any stage reads them
    (record_input_fingerprint's `started` and `config_started`, and
    VersionsRead's `config`): taxjson.toml's entry, part and digest are of
    `config_read`, the bytes the run's settings were parsed from (pipeline/run
    `_run_config`), never of the file as it is by now: the run reads its
    settings before it takes its lock, and an edit in between was recorded
    as what the books were built from (backlog TJ-5994). None: the file
    changed while the run read it, so which version it holds is not known:
    EDITED_DURING_RUN, which no content matches."""
    import hashlib
    fp = input_fingerprint(root, cfg)
    key = _fp_key(root, root / "taxjson.toml")
    if config_read is None:
        fp[key] = EDITED_DURING_RUN
        return fp, None, None
    fp[key] = _run_config_digest_of(config_read)
    return fp, _run_config_part(config_read), hashlib.sha256(config_read).hexdigest()


def _fp_key(root: Path, p: Path) -> str:
    """A fingerprinted file's name: relative to the project, for a
    shared inputs/ folder (lib/project_layout) "inputs/<account>/...",
    for the tobase.map every year shares its path from the project
    ("../tobase.map": _shared_key)."""
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        pass
    if _is_layout(root, p):
        return f"layouts/{p.name}"      # the user's layout: the freeze's copy
    if p == _PL.tobase_map_path(root):
        import os as _os
        return Path(_os.path.relpath(p, Path(root).resolve())).as_posix()
    folder = _PL.inputs_dir(root)
    try:
        rel = p.relative_to(folder)
    except ValueError:
        return p.relative_to(folder.parent).as_posix()
    # The folder as the setting names it: a link `inputs` to another
    # folder keys its files `inputs/...`, as a close-year copy of them
    # does — the books were read as changed by the freeze alone
    # (workflow audit 2026-10).
    return f"{_inputs_folder_name(root, folder)}/{rel.as_posix()}"


def _inputs_folder_name(root: Path, folder: Path) -> str:
    """The last part of `[settings] inputs_dir` as written (or the
    folder's own name)."""
    try:
        v = _PL._settings(root).inputs_dir      # noqa: SLF001
    except Exception:                                   # noqa: BLE001
        v = None
    if isinstance(v, str) and v.strip():
        return Path(v.strip()).expanduser().name or folder.name
    return folder.name


# A fingerprint key of the tobase.map every year shares, said as such in
# what changed (one edit there moves every year's books).
_SHARED_NOTE = " (shared by every year)"


def _shared_key(k: str) -> bool:
    return k.startswith("../")


def _legacy_input_fingerprint(root: Path, cfg: Dict[str, Any]
                              ) -> Dict[str, str]:
    """The format-1 fingerprint (raw taxjson.toml bytes, the old root
    maps, .csv/.tt/.toml only) — to judge a record an older taxjson
    wrote, without calling every project stale after an upgrade."""
    import hashlib
    paths = [root / n for n in _LEGACY_ROOT_INPUTS if (root / n).is_file()]
    for n in sorted((cfg.get("accounts") or {})):
        folder = _PL.inputs_dir(root) / n
        if folder.is_dir():
            paths += sorted(p for p in folder.iterdir()
                            if p.is_file() and not p.name.startswith(".")
                            and p.suffix.lower() in (".csv", ".tt", ".toml"))
    out: Dict[str, str] = {}
    for p in paths:
        try:
            out[_fp_key(root, p)] = hashlib.sha256(
                p.read_bytes()).hexdigest()
        except OSError:
            continue
    return out


# What record_input_fingerprint records for an input edited (added,
# removed) while the run read the inputs: no file's digest is ever this, so
# the books read as stale until the next full run records the input anew,
# whatever the file holds meanwhile, put back as it was included (backlog
# TJ-6001: the record kept its starting digest, which a revert matched).
EDITED_DURING_RUN = "edited-during-run"
# How a diff (_fingerprint_diff) names such an input.
_EDITED_LABEL = "edited while that run read it"

# A stage's digests of one input: before it ran, after (None: no file).
_Written = Tuple[Optional[str], Optional[str]]


class RunWrites:
    """The inputs a full run's own stages may write — an account's elections
    file (the corp-action stage: an answer at its prompt, an auto-election),
    a crypto account's sends.json and the crypto_sends.tt the run generates
    from them (the crypto-sends stage) — as each such stage found and left
    them, in the order the stages ran (`watch`): {fingerprint key: [(digest
    before, after)]}, record_input_fingerprint's `writes`. A change the
    stage's own writers made is the run's own write; one before the first
    stage, between two, after the last, or inside a stage but not by its
    writers is an edit made while the run read its inputs, whoever made it
    (backlog TJ-5994: the three were exempt by name, so an election `tjs
    elections --set` saved during a run was recorded as what the books were
    built from; TJ-6035: so was one saved while a stage that may write the
    file ran, a prompt keeping it open as long as its answer took)."""

    def __init__(self) -> None:
        self.seen: Dict[str, List[_Written]] = {}
        # {fingerprint key: the sha256 of each version of the file a stage
        # whose writers alone changed it found or left} (`watch`): what a
        # stage after it may read, no version in between (TJ-6036).
        self.own: Dict[str, Set[str]] = {}

    def begin(self, work: Optional[Path] = None) -> None:
        """A run starts, under its lock: nothing seen yet, and the journals a
        stage killed midway left in `work` (`watch`) removed."""
        self.seen = {}
        self.own = {}
        if work is None:
            return
        from taxjson.lib.fingerprint_record import RUN_WRITES_PREFIX
        try:
            for j in Path(work).glob(f"{RUN_WRITES_PREFIX}*.jsonl"):
                if j.is_file() and not j.is_symlink():
                    j.unlink()
        except OSError:
            pass                # (one left is no input: never read again)

    @contextlib.contextmanager
    def watch(self, root: Path, paths: Sequence[Path]) -> Iterator[None]:
        """Around a stage that may write `paths`: each one's digest before
        and after it, a file of an account's inputs folder only (the files
        input_fingerprint keys; the crypto_sends.tt a project of shared
        exports generates in work/ is none), the stage's own when its
        writers' journal (lib/fingerprint_record `note_run_write`, named for
        the stage's time in RUN_WRITES_ENV, a new file in work/ that the next
        run's `begin` sweeps when a killed stage leaves it) leads from the one
        to the other, each write from the file as the last one left it; else
        an edit (`_OUTSIDE`). Kept when the stage fails too: it may have
        saved an answer first."""
        import tempfile
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV, RUN_WRITES_PREFIX
        from taxjson.lib.records import sha256_file
        folder = _PL.inputs_dir(root)
        mine = [Path(p) for p in paths if Path(p).parent.parent == folder]
        before = [(_input_digest(root, p), sha256_file(p)) for p in mine]
        try:
            fd, journal = tempfile.mkstemp(prefix=RUN_WRITES_PREFIX, suffix=".jsonl",
                                           dir=str(Path(root) / "work"))
            os.close(fd)
        except OSError:
            journal = ""        # (none: every change in the stage is an edit, safe)
        kept = os.environ.get(RUN_WRITES_ENV)
        if journal:
            os.environ[RUN_WRITES_ENV] = journal
        try:
            yield
        finally:
            if kept is None:
                os.environ.pop(RUN_WRITES_ENV, None)
            else:
                os.environ[RUN_WRITES_ENV] = kept
            wrote = _journal(Path(journal)) if journal else {}
            for p, (was, raw) in zip(mine, before):
                now = _input_digest(root, p)
                end, chain = sha256_file(p), wrote.get(str(p.resolve()), [])
                own = _led(raw, chain, end)
                key = _fp_key(root, p)
                self.seen.setdefault(key, []).append((was if own else _OUTSIDE, now))
                if own:
                    self.own.setdefault(key, set()).update(
                        d for d in (raw, end, *(a for _b, a in chain)) if d is not None)


# A watched input changed inside a stage but not by its writers (RunWrites
# `watch`): a "before" no digest is, so `_edited_during_run` finds it edited.
_OUTSIDE = "changed-outside-the-stage"


def _journal(path: Path) -> Dict[str, List[_Written]]:
    """{file: [(sha256 before, after)]} of the writes a stage's writers
    journalled in `path` (lib/fingerprint_record `note_run_write`), in
    order; the journal removed. A line that cannot be read is no write, and
    a journal that cannot be read, or is not UTF-8, is none: every change in
    the stage an edit."""
    out: Dict[str, List[_Written]] = {}
    try:
        raw = path.read_bytes()
    except OSError:
        return out
    finally:
        with contextlib.suppress(OSError):
            path.unlink()
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return out
    for line in lines:
        try:
            w = json.loads(line)
            out.setdefault(str(w["path"]), []).append((w["before"], w["after"]))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _led(start: Optional[str], writes: Sequence[_Written], end: Optional[str]) -> bool:
    """Whether the writes `writes` (sha256 before, after) lead a file from
    `start` to `end`, each from the file as the one before left it: what the
    stage's writers did, and nothing else (RunWrites `watch`)."""
    last = start
    for b, a in writes:
        if b != last:
            return False
        last = a
    return last == end


# This process's: begun by each `tjs run` (pipeline/run `_run_folders`),
# watched by the corp-action and crypto-sends stages (pipeline/stages
# `_corp_build`, `_stage_crypto_sends`, `stage_own_account_moves`), read
# when the run records what the books were built from (`_run_finish`).
RUN_WRITES = RunWrites()


def _edited_during_run(started: Dict[str, str], now: Dict[str, str],
                       writes: Optional[Dict[str, List[_Written]]] = None) -> List[str]:
    """The fingerprint keys of the inputs that changed between a run's
    start (`started`) and its end (`now`), changed, removed or added
    meanwhile, but by the run's own stages (`writes`, RunWrites): a file
    such a stage wrote is edited only when it changed outside them."""
    writes = writes or {}
    out = []
    for k in sorted(set(started) | set(now) | set(writes)):
        last, outside = started.get(k), False
        for before, after in writes.get(k, ()):
            outside = outside or before != last
            last = after
        if outside or now.get(k) != last:
            out.append(k)
    return out


class VersionsRead(NamedTuple):
    """What a full run's stages read of its inputs (record_input_fingerprint's
    `read`, TJ-6036): `asked`, {a file's resolved path, or the path a stage
    read it through a link by: the sha256 of each version of it (None: no
    file) a stage of the run asked to build from}
    (pipeline/run `_versions_read`: the records the run vouches for,
    taxjson.toml's as each one's `config`); `config`, the sha256 of the
    taxjson.toml bytes the run's settings were parsed from
    (`started_fingerprint`); `own`, the versions the run's own stages' writers
    found or left (RunWrites `own`)."""
    asked: Mapping[str, Collection[Optional[str]]]
    config: Optional[str]
    own: Mapping[str, Collection[str]]


def _inputs_asked(root: Path, cfg: Dict[str, Any], asked: Iterable[str]) -> Dict[str, Path]:
    """{fingerprint key: file} of the run inputs a stage may have read: each
    one there now (`_input_paths`), and each file a stage asked about
    (`asked`, resolved paths) that is gone now but would be one, in a
    configured account's inputs folder (`_account_input`) or a project-root
    map (TJ-6036)."""
    out = {_fp_key(root, p): p for p in _input_paths(root, cfg)}
    gone = {a for a in asked if not os.path.lexists(a)}
    if not gone:
        return out
    for p in (_PL.project_map_path(root, n) for n in _ROOT_INPUTS):
        if str(p.resolve()) in gone:
            out.setdefault(_fp_key(root, p), p)
    folders = {str((_PL.inputs_dir(root) / n).resolve()): _PL.inputs_dir(root) / n
               for n in sorted(cfg.get("accounts") or {})}
    for a in sorted(gone):
        folder = folders.get(str(Path(a).parent))
        if folder is not None:
            p = folder / Path(a).name
            if _account_input(p, _PL.elections_file(folder, root)):
                out.setdefault(_fp_key(root, p), p)
    return out


def _read_in_between(root: Path, cfg: Dict[str, Any], started: Dict[str, str],
                     files: Dict[str, str], read: VersionsRead) -> List[str]:
    """The fingerprint keys of the inputs a stage of the run asked to build
    from (`read`) in a version that is none of the start's (`started`), the
    end's (`files`) or the run's own stages' (`read.own`): edited, added or
    removed and then put back, both while the run read them. The start's and
    the end's fingerprints agree, and the books hold the version in between
    (backlog TJ-6036). taxjson.toml's versions are its bytes': the bytes the
    run's settings were parsed from and its bytes now (whose run-read part is
    the start's, or the key would be edited already); an input recorded as
    none at the start (no file, an elections file with no election) also
    reads right absent."""
    from taxjson.lib.records import sha256_file
    toml = _fp_key(root, root / "taxjson.toml")
    out: List[str] = []
    for key, p in _inputs_asked(root, cfg, read.asked).items():
        # (under the file it resolves to, and under its own path: read
        # through a link that was changed and put back)
        versions = {*read.asked.get(str(p.resolve()), ()),
                    *read.asked.get(os.path.abspath(p), ())}
        if not versions:
            continue
        right: Set[Optional[str]] = set(read.own.get(key, ()))
        right.add(read.config if key == toml else started.get(key))
        right.add(files[key] if key in files and key != toml else sha256_file(p))
        if any(v not in right for v in versions):
            out.append(key)
    return out


def _requirement_raised_alone(root: Path, started: Dict[str, str],
                              files: Dict[str, str],
                              config_started: Any) -> Dict[str, str]:
    """`started` with taxjson.toml's digest as it is now when the one key
    that changed in it while the run read it is requires_taxjson (the
    run's own elections writer raised it: lib/requires
    raise_for_elections), which no stage and no figure reads;
    `config_started` is run_config_state's part at the start."""
    from taxjson.lib.requires import KEY
    key = _fp_key(root, root / "taxjson.toml")
    if started.get(key) in (None, files.get(key)) or key not in files:
        return started
    now = run_config_state(root / "taxjson.toml")
    if now is None or run_config_keys_changed(
            config_started, now[1]) != [f"settings.{KEY}"]:
        return started
    return {**started, key: files[key]}


def record_input_fingerprint(root: Path, cfg: Dict[str, Any], *,
                             booked_twice: Sequence[str] = (),
                             started: Optional[Dict[str, str]] = None,
                             code: Optional[str] = None,
                             config_started: Any = None,
                             solver_not_converged: Sequence[str] = (),
                             writes: Optional[Dict[str, List[_Written]]] = None,
                             read: Optional[VersionsRead] = None) -> List[str]:
    """Called by a successful FULL `tjs run`: what the reports were
    built from, for run-clean's staleness check. `booked_twice`: what
    the run found booked in two accounts (one export file in two
    folders, one broker account in two taxjson accounts), each in one
    line; run-clean and the run's closing list read it back
    (recorded_booked_twice, backlog TJ-0478). `started`: the inputs'
    fingerprint taken when the run started, before any stage read
    them. An input edited (added, removed) while the run read them is
    recorded as EDITED_DURING_RUN, which no content matches, so the books
    read as stale until the next full run, the file put back as it was
    included: the run may have read either version (backlog TJ-0929,
    TJ-6001). `writes`: what the run's own stages wrote of the inputs
    (RunWrites), no edit (backlog TJ-5994). `read`: what its stages read
    (VersionsRead): an input a stage read in a version that is neither the
    start's nor the end's, edited and put back while the run read it, is
    recorded so too (`_read_in_between`, backlog TJ-6036). `code`: the package fingerprint of the
    taxjson that built them (pipeline/freshness), so the filing commands
    refuse books another taxjson built and run-clean says it
    (fingerprint_record `built_by_other_code`).
    `config_started`: taxjson.toml's run-read part at the start
    (run_config_state): requires_taxjson raised alone meanwhile is no
    edit (_requirement_raised_alone). `solver_not_converged`: the accounts
    whose books the superficial-loss solver built without converging
    (pipeline/run), so the filing commands refuse them and run-clean says
    it (fingerprint_record `solver_not_converged`, TJ-5615). Returns those
    inputs' keys."""
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    files = input_fingerprint(root, cfg)
    edited: List[str] = []
    if started is not None:
        if config_started is not None:
            started = _requirement_raised_alone(root, started, files,
                                                config_started)
        edited = _edited_during_run(started, files, writes)
        if read is not None:
            edited = sorted({*edited, *_read_in_between(root, cfg, started, files, read)})
        for k in edited:
            files[k] = EDITED_DURING_RUN
    doc: Dict[str, Any] = {"version": FINGERPRINT_VERSION,
                           "files": files}
    if booked_twice:
        doc["booked_twice"] = [str(x) for x in booked_twice]
    if solver_not_converged:
        doc["solver_not_converged"] = [str(x) for x in solver_not_converged]
    if code:
        doc["code"] = code
    # The country the books were built under: a report command on books
    # of the other country refuses (audit A2-0147).
    try:
        from taxjson.lib.country import settings_country
        doc["country"] = settings_country(settings_of(cfg))
    except ValueError:
        pass
    # (written when it changed: a run that changed nothing writes nothing)
    from taxjson.lib.safe_write import write_changed
    write_changed(work / FINGERPRINT_FILE,
                  json.dumps(doc, indent=1, sort_keys=True) + "\n")
    # The earlier record this run set aside (pipeline/run _drop_run_records)
    # is no longer the last full run's, and the run's mark that it began
    # (RUN_STARTED_FILE) is this record's now: removed after it is written.
    from taxjson.lib.records import remove_written
    for name in (SET_ASIDE_FILE, RUN_STARTED_FILE):
        try:
            remove_written(work / name)
        except OSError:
            pass
    return edited


RUN_UNFINISHED = ("the last `tjs run` did not finish a full run (an --account "
                  "run, or one stopped or failed): the books in work/ are not a "
                  "full run's")


def changed_problem(diff: str) -> RunProblem:
    """The problem of `inputs_changed`'s answer `diff` when the books are not
    the record's (a diff text, or the record's own RunProblem when it cannot
    be read, said in its own sentence, never as an input that changed): the
    one maker of `inputs-changed` for run-clean (`_run_clean_inputs`) and the
    refusals' check (cli/books_checks `_books_older_than_inputs`), so a changed
    input is one text everywhere (backlog TJ-5874)."""
    if isinstance(diff, RunProblem):
        return diff
    return RunProblem("inputs-changed", f"inputs changed since the last full run ({diff})")


def set_aside_problems(aside: str) -> List[RunProblem]:
    """A run that set the last full run's record aside and did not finish a
    full run (`_set_aside_changes`' answer `aside`, not None): what changed
    since that record, when anything did (`changed_problem`), then the
    unfinished run (`run-not-full`, RUN_UNFINISHED). Two facts, two problems,
    for run-clean and the refusals alike (backlog TJ-5874: the refusals said
    them as one)."""
    return ([changed_problem(aside)] if aside else []) \
        + [RunProblem("run-not-full", RUN_UNFINISHED)]


def _set_aside_changes(root: Path, cfg: Dict[str, Any], *,
                       read_upto: Optional[int] = None,
                       unread: Tuple[str, ...] = ()) -> Optional[str]:
    """What changed since the last full run, by its record a later run set
    aside (fingerprint_record SET_ASIDE_FILE): a diff text, "" when nothing
    did (or the record cannot be compared), None when none was set aside.
    `read_upto`, `unread`: as `inputs_changed` reads them (a lock closed
    from these books since is no change here either: backlog TJ-4377)."""
    try:
        doc = _load_fingerprint_doc(root, SET_ASIDE_FILE)
    except FingerprintUnreadable:
        return ""
    if doc is None:
        return None
    if doc.get("version") != FINGERPRINT_VERSION:
        return ""
    try:
        return _record_diff(root, cfg, doc["files"], read_upto=read_upto, unread=unread)
    except (OSError, ValueError):
        return ""


def _record_diff(root: Path, cfg: Dict[str, Any], files: Dict[str, str], *,
                 read_upto: Optional[int], unread: Tuple[str, ...]) -> str:
    """What changed between a record's `files` and the inputs now: a diff
    text, "" for none. `unread`: the names of files the caller writes
    itself, whose changes do not count; `read_upto`: the latest year the
    caller reads, a lock of it or a later one closed from these books since
    no change (`_locks_from_these_books`)."""
    before, now = _kept(files, unread), _kept(input_fingerprint(root, cfg), unread)
    if read_upto is not None and _locks_from_these_books(root, cfg, before, now, read_upto):
        # (the locks only: the prior year's foreign-cash close still
        # counts, PRIOR_FX_CASH_KEY)
        before, now = _without_locked_years(before), _without_locked_years(now)
    return _fingerprint_diff(before, now)


def _kept(fp: Dict[str, str], unread: Tuple[str, ...]) -> Dict[str, str]:
    """`fp` without the files the caller writes itself (`unread`), but a
    record's EDITED_DURING_RUN: what the run found is the run's, whichever
    file it names, and no later write of the caller's made it (backlog
    TJ-5994)."""
    return {k: v for k, v in fp.items()
            if v == EDITED_DURING_RUN or _fingerprint_name(k) not in unread}


BOOKED_TWICE_DO = ("keep each broker account's exports in one "
                   "inputs/<account>/ folder (delete the copy), then "
                   "`tjs run`")


def inputs_changed(root: Path, cfg: Dict[str, Any], *,
                   read_upto: Optional[int] = None,
                   unread: Tuple[str, ...] = ()) -> Optional[str]:
    """Why the books are not the result of the current inputs according
    to the last full run's record: a diff text, "" when they are, None
    when no record exists (NO_FULL_RUN_RECORDED, for every caller). The one
    rule for run-clean and the filing banners. `read_upto`: the latest
    year the caller reads; a lock closed from these books since, of that
    year or later, is no change (`_locks_from_these_books`: check-filed
    after close-year, a re-close); a lock removed or replaced is.
    `unread`: the names of files the caller writes itself, whose changes
    do not count (find-missing-history's write flags: missing_history.tt,
    taxjson.toml). A record that cannot be read is said as its own kind
    (a RunProblem "record-unreadable", its text the diff's), never as an
    input that changed."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable as e:
        return RunProblem("record-unreadable",
                          f"work/{FINGERPRINT_FILE} cannot be read ({e}) — what the "
                          f"last full run was built from is unknown")
    if doc is None:
        return None
    if doc.get("version") == FINGERPRINT_VERSION:
        return _record_diff(root, cfg, doc["files"], read_upto=read_upto, unread=unread)
    # An older record: the old comparison, plus the inputs it did not
    # cover, by mtime against the record itself.
    why = _fingerprint_diff(_kept(doc["files"], unread),
                            _kept(_legacy_input_fingerprint(root, cfg), unread))
    if why:
        return why
    try:
        since = (root / "work" / FINGERPRINT_FILE).stat().st_mtime
    except OSError:
        return why
    legacy = set(_canon_fingerprint(doc["files"]))
    newer = sorted(_fp_key(root, p)
                   for p in _input_paths(root, cfg)
                   if _canon_key(_fp_key(root, p)) not in legacy
                   and p.name != "taxjson.toml" and p.name not in unread
                   and not (p.name in _ELECTIONS_NAMES and _empty_manifest(p))
                   and p.stat().st_mtime > since + 1)
    if newer:
        return "changed: " + ", ".join(newer[:3]) + (
            " ..." if len(newer) > 3 else "")
    return ""


def _lock_ids(fp: Dict[str, str]) -> Dict[int, str]:
    """{year: content hash} of a fingerprint's locks (LOCKED_YEARS_KEY; an
    older record's `locked-years:2023,...` gives each year no hash)."""
    out: Dict[int, str] = {}
    for item in (fp.get(LOCKED_YEARS_KEY) or "").partition(":")[2].split(","):
        y, _eq, h = item.strip().partition("=")
        if y.isdigit():
            out[int(y)] = h
    return out


def _locks_from_these_books(root: Path, cfg: Dict[str, Any], before: Dict[str, str],
                            now: Dict[str, str], year: int) -> bool:
    """Whether the locks that differ between the last full run's record
    (`before`) and the project now leave the books of `year` and earlier
    as a run would build them: none removed, and each added or written
    again since is of `year` or later and was closed from these books as
    they are now: its frozen record holds the inputs the last run read and
    the hashes of the books in work/ now (`book_hashes`: check-filed after
    close-year, a re-close). A lock removed, one of an earlier year, one
    closed from other inputs or from other books (replaced, or put back
    after a run without it: TJ-4311), or one with no record of its books
    (an older close-year's) moves figures a run would change: its rows
    decide where a basis add is booked (US-WASH-22, TJ-0463)."""
    was, locks = _lock_ids(before), _lock_ids(now)
    if set(was) - set(locks):
        return False
    files, paths = frozen_files(before), _lock_paths(root, cfg)
    books: Optional[Dict[str, str]] = None
    for y in sorted(y for y in locks if was.get(y) != locks[y]):
        closed = _closed_from(paths.get(y))
        if y < year or closed is None or _fingerprint_diff(files, frozen_files(closed[0])):
            return False
        books = book_hashes(root, cfg) if books is None else books
        if closed[1] != books:
            return False
    return True


def _closed_from(lock: Optional[Path]) -> Optional[Tuple[Dict[str, str], Dict[str, str]]]:
    """What a lock was closed from, by its `frozen` record (cli/file
    `cmd_close_year`): (the inputs' hashes, the books' hashes). None when
    it holds no such pair or cannot be read."""
    try:
        doc = json.loads(Path(lock).read_text(encoding="utf-8")) if lock else None
    except (OSError, ValueError):
        return None
    fz = (doc.get("frozen") or {}) if isinstance(doc, dict) else {}
    got = (fz.get("inputs"), fz.get("books")) if isinstance(fz, dict) else (None, None)
    return (got[0], got[1]) if all(isinstance(g, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in g.items()) for g in got) else None


def book_hashes(root: Path, cfg: Dict[str, Any]) -> Dict[str, str]:
    """{work/<file>: sha256} of the books close-year locks and the filing
    commands read: each taxable account's gains (report_model
    resolve_gains_files: its wash-adjusted gains, else its plain ones).
    close-year records them in the lock's frozen record (`books`), so a
    lock put in place after a run tells the books it was closed from
    (`_locks_from_these_books`, TJ-4311)."""
    import hashlib
    from taxjson.lib.report_model import resolve_gains_files
    taxable = {n for n, a in typed_accounts(cfg.get("accounts")).items() if a.taxable}
    out: Dict[str, str] = {}
    for a, p in sorted(resolve_gains_files(Path(root) / "work", warn_stale=False).items()):
        if a in taxable:
            try:
                out[f"work/{Path(p).name}"] = hashlib.sha256(Path(p).read_bytes()).hexdigest()
            except OSError:
                continue
    return out


def input_files(root: Path, cfg: Dict[str, Any]) -> List[Path]:
    """Every file `tjs run` reads to build the books (what
    close-year's freeze copies): _input_paths."""
    return _input_paths(root, cfg)


def frozen_files(fp: Dict[str, str]) -> Dict[str, str]:
    """A fingerprint as a lock's frozen record compares it: the files
    only. The set of locked years (LOCKED_YEARS_KEY, a US project's) is
    not an input the year was filed from: closing the year adds its own
    lock to it, so the frozen record (taken before the lock exists)
    never had it (workflow audit 2026-10-22). Nor is the prior year's
    foreign-cash close (PRIOR_FX_CASH_KEY): it is no file of this year,
    and the year's own close in its lock (`fx_cash_v2`) is computed from
    it when the year is closed."""
    return {k: v for k, v in fp.items() if k not in (LOCKED_YEARS_KEY, PRIOR_FX_CASH_KEY)}


def _without_locked_years(fp: Dict[str, str]) -> Dict[str, str]:
    """A fingerprint without the set of locked years (LOCKED_YEARS_KEY)."""
    return {k: v for k, v in fp.items() if k != LOCKED_YEARS_KEY}


def unrecorded_generated(root: Path, before: Dict[str, str],
                         now: Dict[str, str]) -> Dict[str, str]:
    """`now` (the project's fingerprint) without the generated
    crypto_sends.tt a lock's frozen record `before` lacks: a year frozen
    from shared exports before close-year copied it in had generated it
    in work/ (crypto_sends.tt_path), so the copy the next run writes in
    inputs/<account>/ is no input that changed — it follows from the
    frozen sends.json and exports, which are compared (backlog
    TJ-0089)."""
    from taxjson.lib import crypto_sends as cs
    out = dict(now)
    for k in list(out):
        parts = k.split("/")
        if (len(parts) == 3 and parts[0] == _PL.INPUTS
                and parts[2] == cs.TT_NAME and k not in before):
            try:
                if (cs.read_tt(Path(root) / k) or "").startswith(
                        cs.GENERATED_MARK):
                    del out[k]
            except ValueError:
                continue
    return out


def fingerprint_changes(before: Dict[str, str], now: Dict[str, str]
                        ) -> List[str]:
    """The keys whose content differs between two fingerprints, with
    the added and the missing ones (a lock's frozen inputs against
    the project now: frozen_files of each), sorted; the shared / own
    tobase.map treated as _fingerprint_diff does."""
    changed, added, removed = fingerprint_delta(frozen_files(before),
                                                frozen_files(now))
    return sorted(changed + added + removed)


def _fingerprint_name(key: str) -> str:
    """A fingerprint key as the user knows the file (its name)."""
    return str(key).rsplit("/", 1)[-1] or str(key)


def fingerprint_delta(before: Dict[str, str], now: Dict[str, str]
                      ) -> Tuple[List[str], List[str], List[str]]:
    """(changed, added, removed) keys between two fingerprints, each
    sorted — `tjs compare`'s inputs lines; the shared / own
    tobase.map treated as _fingerprint_diff does."""
    before, now = _same_tobase(_canon_fingerprint(before),
                               _canon_fingerprint(now))
    return (sorted(k for k in before.keys() & now.keys()
                   if before[k] != now[k]),
            sorted(now.keys() - before.keys()),
            sorted(before.keys() - now.keys()))


def _same_tobase(before: Dict[str, str], now: Dict[str, str]
                 ) -> Tuple[Dict[str, str], Dict[str, str]]:
    """The year's own tobase.map made the shared one (`tjs
    migrate`), or the shared one copied in as the year's own
    (close-year's freeze), with the same content: the books read the
    same pairs, so `before` is keyed as `now` is."""
    own = _PL.TOBASE_MAP
    for k in [k for k in now if _shared_key(k)]:
        if k not in before and own in before and own not in now \
                and before[own] == now[k]:
            before = dict(before)
            before[k] = before.pop(own)
    if own in now and own not in before:
        for k in [k for k in before if _shared_key(k)]:
            if k not in now and before[k] == now[own]:
                before = dict(before)
                before[own] = before.pop(k)
                break
    return before, now


def _canon_fingerprint(files: Dict[str, str]) -> Dict[str, str]:
    """A fingerprint's files with legacy names keyed by their new name
    (phantoms.json -> missing_history.json; an account's
    <folder>/<account>/manifest.json -> elections.json, its name since
    v3.0.0: _canon_key), so a rename alone — or a record an older taxjson
    wrote — is not a change."""
    return {_canon_key(k): v for k, v in files.items()}


def _canon_key(k: str) -> str:
    """A fingerprint key by the file's name now (_canon_fingerprint)."""
    parts = k.split("/")
    if len(parts) == 3 and parts[2] == _PL.OLD_ELECTIONS:
        return f"{parts[0]}/{parts[1]}/{_PL.ELECTIONS}"
    return _LEGACY_INPUT_NAMES.get(k, k)


def _fingerprint_diff(before: Dict[str, str], now: Dict[str, str]) -> str:
    before, now = _same_tobase(_canon_fingerprint(before),
                               _canon_fingerprint(now))
    # (a record's EDITED_DURING_RUN: said as such, there or not now)
    during = sorted(k for k, v in before.items() if v == EDITED_DURING_RUN)
    changed = sorted(k for k in before.keys() & now.keys()
                     if before[k] != now[k] and k not in during)
    added = sorted(now.keys() - before.keys())
    removed = sorted(before.keys() - now.keys() - set(during))
    parts = []
    for label, items in ((_EDITED_LABEL, during), ("changed", changed), ("added", added),
                         ("removed", removed)):
        if items:
            shown = [k + (_SHARED_NOTE if _shared_key(k) else "")
                     for k in items[:3]]
            parts.append(f"{label}: {', '.join(shown)}"
                         + (" ..." if len(items) > 3 else ""))
    return "; ".join(parts)


def _sub_doc(out: str) -> Optional[Dict[str, Any]]:
    """A sub-command's `--json` document (its stdout), None when it printed
    none (a refusal) or not an object (`_no_doc` says which). `_step_doc`'s
    alone: a step that calls it reads a document by hand (the rule of
    tests/features/checks/test_checklist_steps_read_documents_one_way.py)."""
    try:
        doc = json.loads(out) if out.strip() else None
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _no_doc(sid: str, argv: str, out: str) -> Optional[Result]:
    """Attention when the sub-command `argv` printed something that is no
    JSON document: never read as a clean answer (a step said done, or none
    pending, on output it could not read); None when it printed one, or
    nothing at all. `_step_doc`'s alone, as `_sub_doc`: by itself it let
    nothing at exit 0, and a document without the step's keys, through."""
    if out.strip() and _sub_doc(out) is None:
        return Result(sid, "attention", f"`tjs {argv}` printed no JSON document: "
                                        f"{_last_line(out)[:80]}")
    return None


class _Absent:
    """A key a document does not have. In a shape `_step_doc` checks,
    `(list, _Absent)` is a list or no such key: a key its writer adds only
    with a value, or one the step reads for its words alone, never for its
    verdict. A key whose absence could give a cleaner verdict than the
    document holds (done for attention) is required."""


_NUMBER = (int, float)          # a JSON number (never a boolean)
_OBJECTS = "a list of objects"  # a list whose items are all objects


def _shape_ok(v: Any, want: Any) -> bool:
    """Whether `v` (_Absent() for a missing key) is of the shape `want`: a
    type, _OBJECTS, or a tuple of either (any of them; type(None) where null
    is a value). A boolean is a number only where `bool` is named."""
    if isinstance(want, tuple):
        return any(_shape_ok(v, w) for w in want)
    if want == _OBJECTS:
        return isinstance(v, list) and all(isinstance(x, dict) for x in v)
    return isinstance(v, want) and (want is bool or not isinstance(v, bool))


def _at(v: Any, keys: List[str]) -> List[Any]:
    """The values at the path `keys` under `v`: one, _Absent() where the
    path leaves the document; for a `*` segment, one per value of the
    object there, or per item of the list there (none for an empty
    one)."""
    if not keys:
        return [v]
    if keys[0] == "*" and isinstance(v, (dict, list)):
        items = v.values() if isinstance(v, dict) else v
        return [x for item in items for x in _at(item, keys[1:])]
    if not isinstance(v, dict) or keys[0] == "*":
        return [_Absent()]
    return _at(v.get(keys[0], _Absent()), keys[1:])


def _doc_lacks(sid: str, argv: str, doc: Dict[str, Any],
               need: Dict[str, Any]) -> Optional[Result]:
    """Attention naming `tjs argv` when its document `doc` lacks a key the
    step reads in the shape it reads it (`need`: {key, or dotted path:
    shape}, `_shape_ok`; a `*` segment is every value of the object there,
    `accounts.*.pending`, or every item of the list, `rows.*.action`): a
    key renamed or retyped under the same
    schema_version is never read as nothing to do (the re-read of
    2026-12-05, its first finding). None when it has them all."""
    bad = []
    for path, want in need.items():
        if not all(_shape_ok(v, want) for v in _at(doc, path.split("."))):
            bad.append(path)
    if not bad:
        return None
    return Result(sid, "attention", f"`tjs {argv}` printed a document without "
                                    f"the key(s) this step reads: {', '.join(bad[:3])}"
                                    + (f" +{len(bad) - 3} more" if len(bad) > 3 else ""))


def _step_doc(sid: str, argv: str, code: int, out: str,
              need: Dict[str, Any]) -> Union[None, Result, Dict[str, Any]]:
    """The one reader of a sub-command's `--json` for a checklist step
    (`argv` as the step names it, `code` and `out` its exit code and
    stdout): the document, when it is a JSON object with every key `need`
    names in its shape (`_doc_lacks`); None when it printed nothing at an
    exit other than 0, a refusal the step says from the exit code and
    stderr; else attention naming the command: text that is no JSON
    object (`_no_doc`), nothing at exit 0, or a document without a key the
    step reads. Never an empty answer read as a clean one (`d_carryover`
    read text as `{}` and went on; `d_check_dates` read any object as "0
    rows checked")."""
    if not out.strip():
        return None if code != 0 else Result(
            sid, "attention", f"`tjs {argv}` printed nothing at exit 0")
    doc = _sub_doc(out)
    if doc is None:
        return _no_doc(sid, argv, out)          # (text that is no JSON object)
    return _doc_lacks(sid, argv, doc, need) or doc


# The keys of `tjs sanity --json` the sanity step's verdict reads
# (`_step_doc`): both of its documents print them all (pipeline/sanity
# `_sanity_json_doc`, `_nothing_to_compare_json`).
_SANITY_KEYS = {
    "groups": _OBJECTS, "uncovered_accounts": list, "discrepancies": _OBJECTS,
    "incomplete.notes": _NUMBER, "incomplete.accounts": _NUMBER,
    "incomplete.unread": _NUMBER}


def _sanity_differences(doc: Optional[Dict[str, Any]]) -> str:
    """`2 differ: ZZB.TO (margin), ZZB.TO (margin2)`: the differences in
    quantity `sanity --json` found (`discrepancies`, each with its accounts
    where more than one group was compared, as its table shows them), ""
    for none (the COST and INCOME sections are informational, never the
    step's finding: backlog TJ-0082, TJ-0094)."""
    rows = (doc or {}).get("discrepancies") or []
    if not rows:
        return ""
    groups = (doc or {}).get("groups") or []
    multi = len(groups) > 1 or any(g.get("paired") for g in groups)
    named = [f"{r.get('symbol')} ({'+'.join(r.get('accounts') or [])})" if multi
             else str(r.get("symbol")) for r in rows]
    return (f"{len(rows)} differ: " + ", ".join(named[:3])
            + (f" +{len(named) - 3} more" if len(named) > 3 else ""))


def d_sanity(ctx: Ctx) -> Result:
    """The step's verdict is `tjs sanity`'s own, run here (`--run`; a
    plain `tjs checklist` shows the one it stored): `tjs run` compares
    nothing with the holdings files, and writes no verdict of its own.
    In a folder every year shares, the snapshots of other years the
    year leaves out are counted on the line, as sanity's note names
    them (lib/holdings_dir other_years_files; backlog TJ-5431)."""
    from taxjson.lib.holdings_dir import other_years_files
    n = len(other_years_files(ctx.root))
    r = _sanity_verdict(ctx, n)
    if n:
        r.detail += (f"; {n} snapshot(s) of other years not compared — "
                     f"`tjs sanity` names them")
    return r


def _sanity_verdict(ctx: Ctx, others: int) -> Result:
    """d_sanity's verdict, `tjs sanity`'s own (`others`: the snapshots
    of other years in the folder, which are not the year's)."""
    from taxjson.lib.holdings_dir import in_use
    from taxjson.lib.report_model import resolve_gains_files
    no_files = not in_use(ctx.root, ctx.accounts)
    if no_files:
        _hold = _PL.shown(_PL.holdings_folder(ctx.root), ctx.root)
        manual = Result("sanity", "manual",
                        f"no positions snapshot "
                        f"{'of this year ' if others else ''}in {_hold}/ "
                        f"and no "
                        f"`holdings = [...]` in taxjson.toml — save the "
                        f"broker's positions in {_hold}/, or run `tjs "
                        f"sanity ACCOUNT=FILE.toml` by hand")
        if not resolve_gains_files(Path(ctx.root) / "work"):
            return manual
    # Its --json, never its text: a reworded line turned the step from
    # attention to done with nothing compared (backlog TJ-5676). Through
    # the one reader: nothing printed at exit 0, or a document without a
    # key the verdict reads, said "positions tie" (the re-read's review).
    from taxjson.lib.positions_check import incomplete_line, unchecked_line
    code, out, err = ctx.sub("sanity", "--json")
    doc = _step_doc("sanity", "sanity --json", code, out, _SANITY_KEYS)
    if isinstance(doc, Result):
        return doc
    if doc is None:             # (a refusal: nothing printed, said by its error)
        return Result("sanity", "attention", _last_line(err) or f"exit {code}")
    uncovered = [str(a) for a in doc.get("uncovered_accounts") or []]
    # (with no group to compare, the text's line says there is nothing)
    unchecked = unchecked_line(uncovered, "" if doc.get("groups") else
                               " — nothing to compare with") if uncovered else ""
    if no_files and code == 0 and not unchecked:
        # No holdings file and no account holding a position: nothing
        # the books could be tied to; the broker's own list confirms it.
        return manual
    # (the INCOMPLETE line where sanity's text has one: something compared)
    inc = (doc.get("incomplete") or {}) if doc.get("groups") else {}
    if code == 0 and inc.get("notes"):
        # An account whose configured holdings file is missing was
        # never compared: exit 0 covers the other groups only (2026-09
        # audit R1-324).
        return Result("sanity", "attention", incomplete_line(
            int(inc["notes"]), int(inc.get("accounts") or 0), int(inc.get("unread") or 0),
            _PL.shown(_PL.holdings_folder(ctx.root), ctx.root)))
    if code == 0 and unchecked:
        # An account with positions and no holdings file at all was
        # never tied either (S044-19) — nor when no account has one: a
        # confirm step there let `--done sanity` close it with nothing
        # compared (backlog TJ-0136).
        return Result("sanity", "attention", unchecked)
    if code == 0:
        return Result("sanity", "done", "positions tie to the holdings files")
    return Result("sanity", "attention",
                  _sanity_differences(doc) or _last_line(err) or f"exit {code}")


def _mh_name(ctx) -> str:
    """What the missing-history step names the lines by: OPENING
    cost=unknown lines, in missing_history.tt or any .tt file of the
    account (each item names its own file: backlog TJ-0165)."""
    return "missing-history"


# find-missing-history --json's `why` of an AFFECTS row: what the step says
# makes it short when that is no missing purchase (backlog TJ-0442: a trade
# after a rename; TJ-0439: an in-kind withdrawal NOT booked).
_MH_WHY = {"rename": "a trade after its rename: `tjs renames`",
           "in_kind": "an in-kind withdrawal NOT booked: its INKIND line"}


# find-missing-history --json's lists of rows to fix, which the step reads
# (`_step_doc`; each row's shape is `_mh_rows`' to refuse).
_MH_KINDS = ("affects", "remove", "stale", "replaced")
_MH_KEYS = {k: list for k in _MH_KINDS}


def _mh_rows(doc: Dict[str, Any], kind: str) -> Optional[List[Tuple[str, str, str, Any]]]:
    """(symbol, account, where or "", why) of each row of find-missing-history
    --json's `kind` list; None when the list or a row is not of its shape
    (the step never reads a shape it does not know as nothing to fix)."""
    rows = doc.get(kind)
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        if not (isinstance(r, dict) and isinstance(r.get("symbol"), str) and r["symbol"]
                and isinstance(r.get("account"), str) and r["account"]):
            return None
        out.append((r["symbol"], r["account"], str(r.get("where") or ""), r.get("why")))
    return out


def d_missing_history(ctx: Ctx) -> Result:
    # Its --json, never its text: a reworded heading or row read as
    # "nothing affects the year" (backlog TJ-5694).
    code, out, err = ctx.sub("find-missing-history", "--json")
    if code != 0:
        # Exit 1 is "no base files" / "no transactions loaded", or an
        # input not checked: never "nothing affects the year".
        return Result("missing-history", "blocked", _last_line(err) or f"exit {code}")
    doc = _step_doc("missing-history", "find-missing-history --json", code, out, _MH_KEYS)
    if not isinstance(doc, dict):
        return doc or Result("missing-history", "blocked", f"exit {code}")
    found = {k: _mh_rows(doc, k) for k in _MH_KINDS}
    if any(v is None for v in found.values()):
        return Result("missing-history", "attention",
                      "`tjs find-missing-history --json` printed no document of the "
                      "rows to fix (`affects`, `remove`, `stale`, `replaced`)")
    # Each AFFECTS row, and what makes it short where that is no missing
    # purchase (the step names the fix with the row); each REMOVE, STALE
    # and REPLACED line with where it is.
    syms = [f"{s} ({a}" + (f"; {_MH_WHY[w]})" if w in _MH_WHY else ")")
            for s, a, _w, w in found["affects"] or []]

    def _lines(kind: str) -> Tuple[List[str], List[Tuple[str, str, str]]]:
        rows = found[kind] or []
        return ([f"{s} ({a}{', ' + w if w else ''})" for s, a, w, _y in rows],
                [(s, a, w) for s, a, w, _y in rows])
    remove, remove_keys = _lines("remove")
    stale, stale_keys = _lines("stale")
    replaced, _replaced_keys = _lines("replaced")

    def _shown(items: List[str]) -> str:
        return ", ".join(items[:4]) + (" ..." if len(items) > 4 else "")
    said: List[str] = []
    # The year's sales at an unknown cost (units an OPENING cost=unknown
    # line opens): the run routes each out of the totals to manual
    # reporting (CA-ACB-11) and the step names it with the cost to add
    # (backlog TJ-2770). A question when it is the only finding: the
    # files cannot tell the cost, so a DONE mark (the sale is reported
    # by hand) answers the sales it saw; a later one asks again.
    if (unknown := _unknown_cost_rows(ctx)):
        said.append(_unknown_cost_said(unknown, ctx.year))
        syms = [t for t in syms if not _said_by_hand(t, unknown)]
        # A line whose units were sold at an unknown cost (the source
        # of a row) is in use: never offered for removal (a REMOVE row,
        # TJ-3237) nor for deletion (a STALE row: another account's sale
        # drew on it through the shared pool, TJ-3249), whatever
        # find-missing-history's heuristic made of its own account's
        # rows — the step gives the one route and asks the question.
        used = {(src.get("symbol"), src.get("account"), src.get("where"))
                for r in unknown for src in r.get("sources") or []}

        def _in_use(k: Tuple[str, str, str]) -> bool:
            return any((k[0], k[1]) == (u[0], u[1]) or (k[2] and k[2] == u[2])
                       for u in used)
        remove = [t for t, k in zip(remove, remove_keys) if not _in_use(k)]
        stale = [t for t, k in zip(stale, stale_keys) if not _in_use(k)]
    if remove:
        said.append(f"{len(remove)} {_mh_name(ctx)} entr"
                    f"{'y is' if len(remove) == 1 else 'ies are'} a real "
                    f"short or a written option — remove: {_shown(remove)}")
    if stale:
        said.append(f"{len(stale)} {_mh_name(ctx)} entr"
                    f"{'y still opens its' if len(stale) == 1 else 'ies still open their'}"
                    f" units though the purchase is in the books now — "
                    f"delete: {_shown(stale)}")
    if replaced:
        said.append(f"{len(replaced)} {_mh_name(ctx)} entr"
                    f"{'y is' if len(replaced) == 1 else 'ies are'} replaced "
                    f"by an opening snapshot: "
                    f"{'it opens' if len(replaced) == 1 else 'they open'} "
                    f"nothing and the sales are in the totals — delete: "
                    f"{_shown(replaced)}")
    if said:
        only = bool(unknown) and not (remove or stale or syms or replaced)
        # The Next line follows the rows at an unknown cost (TJ-3213);
        # beside other findings, those first.
        do = ""
        if unknown:
            do = _unknown_cost_do(_first_run().unknown_cost_advice(unknown)[0],
                                  len(unknown))
            if not only:
                do = ("fix what `tjs find-missing-history` lists, then: "
                      + do)
        return Result("missing-history", "attention",
                      "; ".join(said)
                      + (f"; {len(syms)} position(s) with missing basis "
                         f"affect {ctx.year}" if syms else ""),
                      question=only, answers=unknown_cost_keys(unknown),
                      do=do)
    if syms:
        return Result("missing-history", "attention",
                      f"{len(syms)} position(s) with missing basis affect "
                      f"{ctx.year}: {_shown(syms)}")
    return Result("missing-history", "done", "nothing affects the year")


def _said_by_hand(pair: str, unknown: List[Dict[str, Any]]) -> bool:
    """Whether find-missing-history's AFFECTS row `pair` ("SYMBOL
    (account…)") is a row the run reports by hand because the broker
    marks its trade closing (the stored row's `marked_close` source):
    said with the unknown-cost rows, so not counted again as a position
    with missing basis (backlog TJ-5374)."""
    sym, _, rest = pair.partition(" (")
    acct = re.split(r"[;,)]", rest, maxsplit=1)[0]
    return any(src.get("marked_close") and src.get("symbol") == sym
               and src.get("account") == acct
               for r in unknown for src in r.get("sources") or [])


def _first_run():
    from taxjson.lib import first_run as fr
    return fr


def _unknown_cost_do(kind: str, n: int) -> str:
    """The Next line for the rows at an unknown cost alone (Result.do),
    by what unknown_cost_advice found: a cost to add, a short's sale to
    add, or a report by hand (backlog TJ-3213)."""
    row = "sale" if n == 1 else "sales"
    if kind == "cost":
        return ("give the OPENING cost=unknown line the cost (or `tjs "
                "opening` from a positions report), then `tjs run`; or "
                f"report the {row} by hand: `tjs checklist --done "
                "missing-history`")
    if kind == "short-sale":
        return ("add the short's own sale as a .tt line in place of the "
                "OPENING cost=unknown line, then `tjs run`; or report the "
                f"{'buy' if n == 1 else 'buys'} by hand: `tjs checklist "
                "--done missing-history`")
    return (f"report {'it' if n == 1 else 'them'} by hand (`tjs "
            f"form-export` lists {'it' if n == 1 else 'them'}), then `tjs "
            f"checklist --done missing-history`; `tjs find-missing-history` "
            f"names what opened the units")


def stored_unknown_cost(root: Path, year: Any) -> List[Dict[str, Any]]:
    """The year's rows at an unknown cost the last `tjs run` recorded in
    reports/run_summary.json (lib/first_run.unknown_cost_sales: the one
    list, read here rather than the gains files again; backlog
    TJ-3216). [] without a summary for `year`."""
    fr = _first_run()
    doc = _load_json(Path(root) / "reports" / fr.SUMMARY_FILE)
    if doc is None or str(doc.get("year")) != str(year):
        return []
    return [r for r in (doc.get("unknown_cost_sales") or [])
            if isinstance(r, dict) and r.get("symbol") and r.get("date")]


def _unknown_cost_rows(ctx: Any) -> List[Dict[str, Any]]:
    """The stored rows for the checklist's context; [] for one with no
    project folder (a test's stand-in that holds only the
    find-missing-history text)."""
    root = getattr(ctx, "root", None)
    return stored_unknown_cost(Path(root), ctx.year) if root else []


def unknown_cost_keys(rows: List[Dict[str, Any]]) -> List[str]:
    """The question's keys, one per row: account, symbol, date, the
    quantity (written whole) and the row's place among that day's rows
    of the symbol in the account, so a sale added or changed later asks
    again (backlog TJ-3215)."""
    from taxjson.lib.report_fmt import qty_text
    seen: Dict[Tuple[str, str, str], int] = {}
    out = []
    for r in rows:
        k = (str(r.get("account") or ""), str(r.get("symbol") or ""),
             str(r.get("date") or ""))
        place = seen.get(k, 0)
        seen[k] = place + 1
        out.append(f"{k[0]}|{k[1]}|{k[2]}|{qty_text(float(r.get('qty') or 0.0))}"
                   f"|{place}|{r.get('kind') or 'sale'}")
    return sorted(set(out))


def _unknown_cost_said(rows: List[Dict[str, Any]], year: int) -> str:
    """The step's finding for the rows at an unknown cost: each row
    (symbol, account, date) first — the summary's `! ` line cuts the
    detail at 100 columns and keeps the row — then the advice
    (lib/first_run.unknown_cost_advice: the OPENING cost=unknown line
    the units came by and the cost to give it, a short's sale to add, or
    a report by hand)."""
    fr = _first_run()
    n = len(rows)
    # (the first row first, whatever the phrase's length: the summary's
    # `! ` line cuts the detail at 100 columns and must keep it)
    first = (f"{rows[0]['symbol']} {rows[0]['date']} ({rows[0]['account']})"
             + (f" and {n - 1} more" if n > 1 else ""))
    _kind, _fix, advice = fr.unknown_cost_advice(rows)
    return (f"{first}: {fr.unknown_cost_phrase(rows)}, out of {year}'s "
            f"totals — {advice}")


def _zero_value_elections(ctx: Ctx) -> int:
    """Taxable spin-offs/mergers the last run booked at $0 (the "0 to
    defer" FMV): `run` names each in <acct>_corp_spinoff_value.diag."""
    n = 0
    for p in ctx.cache.glob("*_corp_spinoff_value.diag"):
        try:
            n += sum(1 for ln in p.read_text(encoding="utf-8").splitlines()
                     if ln.startswith("warning:"))
        except OSError:
            continue
    return n


# The keys of `tjs elections --pending --json` the elections step reads
# (`_step_doc`): each account's pending events (the command prints the list
# for every account it names: pipeline/run `_load_pending_agg`), and the
# saved elections the project's country does not know (always printed, []
# for none: cli/elections `_elect_pending_view`; absent, it read as none).
_PENDING_KEYS = {"accounts": dict, "accounts.*.pending": _OBJECTS,
                 "wrong_country": _OBJECTS}


def d_elections(ctx: Ctx) -> Result:
    """The pending corp-action elections, from `elections --pending
    --json` and the saved ones from `elections --json`, never their text
    (backlog TJ-5676): its detail is the line the text ends with (lib/
    corp_views `pending_next_line`)."""
    code, out, err = ctx.sub("elections", "--pending", "--json")
    # A deferred FMV is an unresolved election too: booked at $0 it
    # carries no income and a $0 cost for the new shares (R1-11).
    zero = _zero_value_elections(ctx)
    if zero:
        # Only the project country's rollover (A2-1245): s.86.1 and
        # allocated_acb_cad in Canada, §355 and allocated_acb in the US.
        roll = ("a §355 spin-off's allocated_acb"
                if is_us(ctx.settings.country)
                else "an s.86.1 rollover's allocated_acb_cad")
        return Result("elections", "attention",
                      f"{zero} spin-off/merger(s) booked at $0 — set "
                      f"fmv_per_share (or {roll}) "
                      f"with `tjs elections` (see "
                      f"the .sum DIAGNOSTICS)")
    # Through the one reader: nothing printed at exit 0, or a document
    # whose `accounts` (or an account's `pending`) was renamed, said "none
    # pending" (the re-read's review).
    doc = _step_doc("elections", "elections --pending --json", code, out, _PENDING_KEYS)
    if isinstance(doc, Result):
        return doc
    if doc is None:
        return Result("elections", "blocked", _last_line(err) or f"exit {code}")
    events = [(a, ev) for a, d in sorted(doc["accounts"].items()) for ev in d["pending"]]
    if not events and not doc["wrong_country"]:
        return Result("elections", "done", "none pending")
    saved: Dict[str, Any] = {}
    if events:
        scode, sout, serr = ctx.sub("elections", "--json")
        sdoc = _step_doc("elections", "elections --json", scode, sout, {"accounts": dict})
        if isinstance(sdoc, Result):
            return sdoc
        if sdoc is None:
            return Result("elections", "blocked", _last_line(serr) or f"exit {scode}")
        saved = sdoc["accounts"]

    def _elected(acct: str, ev: Dict[str, Any]) -> bool:
        rec = (saved.get(acct) or {}).get(str(ev.get("event_id") or ""))
        return isinstance(rec, dict) and rec.get("saved", True) is not False
    from taxjson.lib.corp_views import pending_next_line
    return Result("elections", "attention", pending_next_line(
        sum(1 for a, ev in events if not _elected(a, ev)), len(events)))


def _us_self_sends(rep: Dict[str, Any], country: Any) -> List[str]:
    """The ids of a US project's sends recorded as `self` (the crypto-sends
    step's question keys); none in Canada, where a gift can be booked."""
    if not is_us(country):
        return []
    return sorted(e["id"] for a in rep["accounts"].values()
                  for e in a["sends"] if e.get("decision") == "self")


def d_crypto_sends(ctx: Ctx) -> Result:
    """Offline and fast: the sidecars + inputs/<acct>/sends.json + the
    ids recorded in the generated crypto_sends.tt — no price lookups."""
    from taxjson.lib import crypto_sends as cs
    names = _accounts_of(ctx, "crypto")
    if not names:
        return Result("crypto-sends", "n/a", "no crypto account configured")
    files = None
    unreadable = False
    if is_us(ctx.settings.country) and ctx.year >= 2025:
        try:
            files = _run_helpers(ctx).crypto_broker_files(ctx.root, ctx.cfg)
            cs.require_separate_custody(ctx.cfg, files)
        except cs.MixedCustody as error:
            return Result("crypto-sends", "attention", str(error))
        except SystemExit:
            # An export it cannot read stops the reader: the step goes on
            # without the files, as it does below.
            unreadable = True
    if not any((ctx.cache / f"{n}_{b}_transfers.json").is_file()
               for n in names for b in ("kraken", "coinbase")):
        # Every crypto folder empty: the run skips the account, so
        # "run `tjs run`" looped (audit 2026-10-22, item 12).
        empty = [n for n in names
                 if not _data_files(_PL.inputs_dir(ctx.root) / n)]
        if empty and len(empty) == len(names):
            where = _inputs_label(ctx.root)
            return Result("crypto-sends", "blocked",
                          f"{', '.join(f'{where}/{n}' for n in empty)} "
                          f"{'is' if len(empty) == 1 else 'are'} empty: "
                          f"add exports or delete "
                          + ", ".join(f"[accounts.{n}]" for n in empty),
                          cmd="-")
        return Result("crypto-sends", "blocked",
                      "no crypto transfer evidence in work/ — run `tjs run`")
    # A crypto account not parsed yet: a send to it reads as unmatched
    # and undecided (A2-0359) — the books are not ready to judge.
    # (The command's own guard, crypto_sends.stale_evidence.)
    run = _run_helpers(ctx)
    try:
        if files is None and not unreadable:
            files = run.crypto_broker_files(ctx.root, ctx.cfg)
        unparsed = ([] if files is None else cs.stale_evidence(
            ctx.cache, files,
            skip=_transfers_accounts(ctx.cfg)))
    except SystemExit:
        unparsed = []
    if unparsed:
        return Result("crypto-sends", "blocked",
                      f"the transfer evidence is not current for "
                      f"{'; '.join(unparsed)} — a send may look unmatched; "
                      f"run `tjs run`")
    try:
        rep = cs.build_report(ctx.root, ctx.cfg, files, None, with_pool=False)
    except ValueError as e:
        return Result("crypto-sends", "attention", str(e))
    undecided, stale, total, refused, dups = [], [], 0, [], []
    overridden = []
    for n, a in rep["accounts"].items():
        total += len(a["sends"])
        overridden += [o["id"] for o in a.get("overridden") or []]
        if a["undecided"]:
            undecided.append(f"{n}: {a['undecided']}")
        refused += [e["refused"] for e in cs.refused_entries(a)]
        if cs.tt_stale_ids(a, Path(a["tt_file"])):
            stale.append(n)
        # A hand-written .tt line selling what crypto_sends.tt sells:
        # both are booked (A2-0127).
        dups += cs.duplicate_lines(_PL.inputs_dir(ctx.root) / n,
                                   cs.disposing_entries(a))
    if dups:
        d0 = dups[0]
        return Result("crypto-sends", "attention",
                      f"{len(dups)} hand-written .tt line(s) sell a send "
                      f"crypto_sends.tt also sells — counted twice: "
                      f"{d0['file']} line {d0['line']} ({d0['id']})"
                      + (" ..." if len(dups) > 1 else "")
                      + " — delete the hand-written line, or record the "
                        "send as `self`")
    if refused:
        return Result("crypto-sends", "attention",
                      "Saved crypto send decisions cannot be booked: "
                      + "; ".join(refused))
    if overridden:
        # A saved gift/payment the pairing overrode is not booked
        # (re-audit A2-0004): never "every send arrived".
        return Result("crypto-sends", "attention",
                      f"saved gift/payment now paired with an arrival "
                      f"(booked as your own move, NOT as the decision): "
                      f"{', '.join(overridden)} — `tjs crypto-sends "
                      f"ACCOUNT` says how to unpair or confirm it")
    if undecided:
        return Result("crypto-sends", "attention",
                      f"undecided send(s) — {', '.join(undecided)}; "
                      f"decide with `tjs crypto-sends ACCOUNT --set ID=...`")
    if stale:
        return Result("crypto-sends", "attention",
                      f"crypto_sends.tt out of date for {', '.join(stale)} — "
                      f"`tjs crypto-sends ACCOUNT --write`")
    # A US gift has no way to leave the books (US-SEND-02, TJ-0928): a
    # send recorded `self` may be one, and only the person can tell.
    kept = _us_self_sends(rep, ctx.settings.country)
    if kept:
        return Result("crypto-sends", "attention",
                      f"{len(kept)} send(s) recorded as self: their coins "
                      f"and basis stay in your books, because taxjson "
                      f"cannot book a US gift yet (docs/limits.md). If one "
                      f"was a gift, work out later sales of that coin by "
                      f"hand; if none was, `tjs checklist --done "
                      f"crypto-sends`",
                      question=True, answers=kept)
    return Result("crypto-sends", "done",
                  f"{total} unmatched send(s), all decided" if total
                  else "every send arrived on another exchange")


def _books_for_this_year(ctx: Ctx) -> Optional[Result]:
    """blocked/attention for the steps that compare the taxable books
    (audit, form-export) when work/ was built for another tax year or a
    wash-adjusted file is older than its inputs — otherwise their
    mismatch text blames missing history or an export bug (S068-16) or they
    say done over stale numbers (S067-12). None when the books are fine
    or cannot be judged (the command's own error is then reported)."""
    from taxjson.lib.report_model import resolve_gains_files, stale_wash_inputs
    taxable = {n for n, a in ctx.accounts.items() if a.taxable}
    try:
        files = {a: p for a, p in resolve_gains_files(ctx.cache).items()
                 if a in taxable}
    except Exception:
        return None
    other, stale = [], []
    for a, pth in sorted(files.items()):
        try:
            doc = json.loads(Path(pth).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        summ = doc.get("summary") if isinstance(doc, dict) else None
        yr = summ.get("year") if isinstance(summ, dict) else None
        if yr is not None and str(yr) != str(ctx.year):
            other.append(f"{a}: {yr}")
        if Path(pth).name.endswith("_gains_wash.json") \
                and stale_wash_inputs(Path(pth)):
            stale.append(a)
    if other:
        return Result("", "blocked",
                      f"work/ was built for another tax year "
                      f"({', '.join(other)}; [settings] year is {ctx.year}) "
                      f"— rebuild with `tjs run`")
    if stale:
        return Result("", "attention", _stale_wash_words(ctx, stale))
    return None


def _stale_wash_words(ctx: Ctx, stale: List[str]) -> str:
    """The checks' words for the accounts `stale` whose wash-adjusted books
    are stale: not the file the last wash pass wrote (report_model
    wash_replaced: backlog TJ-6000), or older than their inputs."""
    from taxjson.lib.report_model import wash_replaced
    gone = [n for n in stale if wash_replaced(ctx.cache / f"{n}_gains_wash.json")]
    older = [n for n in stale if n not in gone]
    return "; ".join(
        ([f"the wash-adjusted books of {', '.join(gone)} are not the files the last "
          f"wash pass wrote (copied over or restored since)"] if gone else [])
        + ([f"the wash-adjusted books of {', '.join(older)} are older than their "
            f"inputs (a `run --account` skipped the cross-account pass)"] if older else [])
    ) + " — run `tjs run`"


def _audit_tie_out(doc: Dict[str, Any]) -> Optional[Tuple[int, int, int, int]]:
    """(tied, MISMATCHED, not found, tied to MANUAL REPORTING) of `tjs audit
    --json`'s dispositions, as its text's tie-out line counts them
    (bin/taxjson_audit `render_reconciliation`): each event's `tie_out`
    `ties` true, false, or null and neither `manual` nor `out_of_scope`;
    an unknown-cost sale tied to the hand-reported row (A2-1150; the
    form-export step asks for those). None when the document has no
    `events` list, or an event no `tie_out` object with a `ties` key: the
    step never reads a shape it does not know as a clean audit."""
    events = doc.get("events")
    if not isinstance(events, list):
        return None
    ties = []
    for e in events:
        tie = e.get("tie_out") if isinstance(e, dict) else None
        if not isinstance(tie, dict) or "ties" not in tie:
            return None
        ties.append(tie)
    return (sum(1 for t in ties if t["ties"] is True),
            sum(1 for t in ties if t["ties"] is False),
            sum(1 for t in ties if t["ties"] is None and not t.get("out_of_scope")
                and not t.get("manual")),
            sum(1 for t in ties if t.get("manual") and t["ties"] is not False))


def d_audit(ctx: Ctx) -> Result:
    st = _books_for_this_year(ctx)
    if st is not None:
        st.id = "audit"
        return st
    # A run deferred at a corp-action election: the account's book is
    # incomplete, nothing can tie yet (2026-10 workflow audit).
    pending = sorted(n for n in ctx.accounts
                     if (ctx.cache / f"{n}_pending_elections.json").is_file())
    if pending:
        return Result("audit", "blocked",
                      f"corp-action elections pending for "
                      f"{', '.join(pending)} — `tjs elections --pending`, "
                      f"then `tjs run`")
    # Its --json, never its text: a reworded tie-out line at exit 0 read
    # as "0 disposition(s) tied", done (backlog TJ-5694).
    code, out, err = ctx.sub("audit", "--json")
    # (its dispositions' shape is `_audit_tie_out`'s to refuse, in its words)
    doc = _step_doc("audit", "audit --json", code, out,
                    {"events": (list, _Absent), "failed": (bool, _Absent)})
    if isinstance(doc, Result):
        return doc
    if doc is None:
        return Result("audit", "blocked", _error_line(err) or f"exit {code}")
    counts = _audit_tie_out(doc)
    if counts is None:
        # A document whose dispositions or tie-out it cannot read is never
        # a clean audit.
        return Result("audit", "attention", "`tjs audit --json` printed a document "
                                            "without each disposition's tie-out")
    events, bad, notfound, manual = counts
    if bad:
        return Result("audit", "attention", f"{bad} disposition(s) MISMATCHED")
    if notfound:
        return Result("audit", "attention",
                      f"{notfound} disposition(s) not found in the gains file "
                      f"— stale books? re-run `tjs run`")
    if code != 0 or doc.get("failed") is not False:
        return Result("audit", "attention", _error_line(err) or f"exit {code}")
    return Result("audit", "done", f"{events} disposition(s) tied"
                  + (f"; {manual} sale(s) with unknown cost (no purchase "
                     f"in your files) routed to manual "
                     f"reporting (see the form-export step)" if manual else ""))


def d_wash_reviewed(ctx: Ctx) -> Result:
    names = _accounts_of(ctx, "taxable") + _accounts_of(ctx, "crypto")
    trade_basis = (str(ctx.settings.tax_date or "").lower() == "trade"
                   or (not ctx.settings.tax_date
                       and is_us(ctx.settings.country)))
    from taxjson.lib.report_model import stale_wash_inputs
    denied = perm = 0.0
    flags: set = set()
    seen = False
    # Every taxable book must be read, current and built for this year —
    # a total over the readable subset marked the step done while a
    # denial went unreviewed (R1-338 unreadable, S067-11 missing, S067-12
    # stale wash pass, S068-16 work/ built for another year).
    unreadable: List[str] = []
    missing: List[str] = []
    stale: List[str] = []
    other_year: List[str] = []
    for n in names:
        f = ctx.cache / f"{n}_gains_wash.json"
        if not f.is_file():
            f = ctx.cache / f"{n}_gains.json"
        if not f.is_file():
            if _data_files(_PL.inputs_dir(ctx.root) / n):
                missing.append(n)
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable.append(f"work/{f.name}")
            continue
        if not isinstance(doc, dict):
            unreadable.append(f"work/{f.name}")
            continue
        if f.name.endswith("_gains_wash.json") and stale_wash_inputs(f):
            stale.append(n)
        _yr = (doc.get("summary") or {}).get("year") \
            if isinstance(doc.get("summary"), dict) else None
        if _yr is not None and str(_yr) != str(ctx.year):
            other_year.append(f"{n}: {_yr}")
        seen = True
        # Same year basis as every other denial total (the gains file
        # is already year-scoped on it): a loss traded Dec 31 that
        # settles in January belongs to the settle year (R1-158).
        for t in doc.get("transactions") or []:
            if not isinstance(t, dict):
                continue
            when = (t.get("date") if trade_basis
                    else t.get("date_settle") or t.get("date"))
            if not str(when or "").startswith(str(ctx.year)):
                continue
            denied += float(t.get("disallowed_amount") or 0)
            perm += float(t.get("permanently_disallowed") or 0)
        # Warn-only manual-check flags (a warrant/right, an adjusted
        # series or a futures option bought in a loss's window:
        # CA-SL-14/15, US-WASH-14/15) deny nothing, so the totals above
        # never see them; the step said "no superficial losses" over
        # them (A2-0413).
        for w in doc.get("option_replacement_warnings") or []:
            if isinstance(w, dict) and str(w.get("loss_date") or "") \
                    .startswith(str(ctx.year)):
                flags.add(f"{w.get('loss_symbol')} {w.get('loss_date')} "
                          f"[{w.get('rule')}]")
        # The engine's manual checks on unknown-cost dispositions
        # (lib/missing_history.loss_warning_text): the books deny
        # nothing for them either, and the step said "no wash sales"
        # over the engine's "verify manually" (backlog TJ-0551).
        for w in doc.get("superficial_loss_warnings") or []:
            if isinstance(w, dict) and str(w.get("loss_date") or "") \
                    .startswith(str(ctx.year)):
                flags.add(f"{w.get('symbol')} {w.get('loss_date')} "
                          f"[unknown cost in the window]")
    blockers = []
    if unreadable:
        blockers.append(f"cannot read {', '.join(unreadable)}")
    if missing:
        blockers.append(f"no gains file for {', '.join(missing)}")
    if other_year:
        blockers.append(f"work/ built for another year ({', '.join(other_year)}"
                        f"; [settings] year is {ctx.year})")
    if blockers:
        return Result("wash-reviewed", "blocked",
                      "; ".join(blockers) + " — re-run `tjs run`")
    if not seen:
        return Result("wash-reviewed", "blocked", "no gains files — run `tjs run`")
    if stale:
        return Result("wash-reviewed", "attention", _stale_wash_words(ctx, stale))
    # US projects in §1091's words, never CRA's (S049-14).
    _us = is_us(ctx.settings.country)
    # A loss on one listing with the other listing bought in its window,
    # the pair neither joined nor ruled DISTINCT (lib/xlist_loss_radar):
    # the books deny nothing until ticker.map answers it.
    from taxjson.lib.xlist_loss_radar import open_findings
    xl = [f"{f['loss_symbol']}/{f['other_symbol']}"
          for f in open_findings(ctx.root)]
    if xl:
        return Result("wash-reviewed", "attention",
                      f"{len(xl)} possible "
                      f"{'wash sale' if _us else 'superficial loss'}(s) "
                      f"across listings: {', '.join(xl[:4])}"
                      f"{' ...' if len(xl) > 4 else ''} — add the TOBASE "
                      f"(one security) or DISTINCT (two) line to ticker.map "
                      f"(`tjs ticker-map --suggest`)")
    flag_note = ""
    if flags:
        shown = sorted(flags)
        flag_note = (f"{len(shown)} warn-only manual-check flag(s) "
                     f"(nothing denied by the books): "
                     f"{', '.join(shown[:4])}"
                     f"{' ...' if len(shown) > 4 else ''} — decide each "
                     f"by hand (`tjs wash-sales` lists them)")
    # A loss with a fund ticker.map declares SIMILAR bought in the
    # window (lib/similar): the books deny nothing; the user decides.
    from taxjson.lib import similar as _SIM
    sim_note = _SIM.checklist_note(_SIM.open_findings(ctx.root))
    flag_note = "; ".join(n for n in (flag_note, sim_note) if n)
    if perm > 0.005:
        return Result("wash-reviewed", "manual",
                      f"{M.shown(perm, 2):,.2f} permanently denied ("
                      f"{'IRA' if _us else 'registered-account or affiliated-person'}"
                      f" repurchase) "
                      f"— confirm each with `tjs wash-sales`"
                      + (f"; {flag_note}" if flag_note else ""))
    if flag_note:
        return Result("wash-reviewed", "manual",
                      (f"{M.shown(denied, 2):,.2f} denied; " if denied > 0.005 else "")
                      + flag_note)
    if denied > 0.005:
        return Result("wash-reviewed", "done",
                      f"{M.shown(denied, 2):,.2f} denied, all recoverable "
                      + ("(added to the replacement's basis)" if _us
                         else "(added to ACB)"))
    return Result("wash-reviewed", "done",
                  "no wash sales" if _us else "no superficial losses")


def d_filing_positions(ctx: Ctx) -> Result:
    """The .tt ALLOWLOSS lines (lib/loss_overrides): n/a without one; each
    position taken is listed for the user to confirm (manual); a line the
    final books did not resolve to one denied sale is attention."""
    from taxjson.lib import loss_overrides as LO
    from taxjson.lib import loss_override_note as LON
    expected = LO.read_state(ctx.cache)
    if not expected:
        return Result("filing-positions", "n/a",
                      f"no {LON.KEYWORD} line in the accounts' .tt files")
    files: Dict[str, Path] = {}
    for n in sorted({o["account"] for o in expected}):
        f = ctx.cache / f"{n}_gains_wash.json"
        if not f.is_file():
            f = ctx.cache / f"{n}_gains.json"
        if f.is_file():
            files[n] = f
    items = LO.gather(files)
    probs = LO.problems(items, expected, spellings=LO.map_view(ctx.root))
    if probs:
        return Result("filing-positions", "attention",
                      f"{len(probs)} {LON.KEYWORD} line(s) name no single "
                      f"denied loss — {probs[0]}"
                      + (" ..." if len(probs) > 1 else "")
                      + " (`tjs run` stops on it)",
                      do=f"fix or delete the {LON.KEYWORD} line(s) named, "
                         f"then `tjs run`")
    verb = "disallow" if is_us(ctx.settings.country) else "deny"
    shown = []
    for it in items:
        for s in it.get("sales") or []:
            shown.append(f"{s['account']} {s['date']} {s['symbol']} "
                         f"({M.shown(s['would_disallow'], 2):,.2f} the rule would "
                         f"{verb}; reason \"{it.get('reason')}\")")
    return Result("filing-positions", "manual",
                  f"{len(shown)} filing position(s) taken against the "
                  f"rule: {'; '.join(shown[:3])}"
                  f"{' ...' if len(shown) > 3 else ''} — confirm each "
                  f"(`tjs sum` lists them under FILING POSITIONS)")


def _us_expired_options(ctx: Ctx) -> Result:
    """US projects (S066-15): option-boundary is a Canadian (s.49)
    command, but the missing-expiry-row check applies to both long and
    written contracts — run it on the taxable base books directly."""
    from taxjson.model.transaction import TaxTransaction
    from taxjson.lib.option_boundary import expired_open
    names = _accounts_of(ctx, "taxable")
    docs, bad = _base_docs_checked(ctx, names)
    if bad:
        return Result("option-boundary", "blocked",
                      f"unreadable: {', '.join(bad)} — re-run `tjs run`")
    if not docs:
        return Result("option-boundary", "blocked",
                      "no work/*_base.json — run `tjs run`")
    found = []
    fields = TaxTransaction.__dataclass_fields__
    for name, d in sorted(docs.items()):
        txs = []
        for r in (d.get("transactions") or []):
            if not isinstance(r, dict):
                continue
            try:
                txs.append(TaxTransaction(**{k: v for k, v in r.items()
                                             if k in fields}))
            except TypeError:
                continue
        found += [dict(x, account=x["account"] or name) for x in
                  expired_open(txs, ctx.year, today=ctx.today,
                               tax_date=_tax_date_of(ctx),
                               country=ctx.settings.country or None)]
    if found:
        shown = ", ".join(f"{x['symbol']} {x['quantity']:g} ({x['account']}, "
                          f"expired {x['expiry']})" for x in found[:3])
        _closing = [x for x in found if x.get("broker_closing")]
        return Result("option-boundary", "attention",
                      f"{len(found)} option position(s) still open past "
                      f"expiry: {shown}{' ...' if len(found) > 3 else ''} — "
                      f"import the expiry, exercise or assignment row"
                      + (f" ({len(_closing)} opened by a trade the broker "
                         f"codes CLOSING, IB code C: add the missing "
                         f"purchase instead — `tjs find-missing-history`)"
                         if _closing else ""))
    return Result("option-boundary", "done",
                  "no option position open past its expiry")


def _tax_date_of(ctx: Ctx) -> str:
    from taxjson.lib.country import settings_tax_date
    return settings_tax_date(ctx.settings)


_ATTENTION_PHRASES = (
    ("import the expiry", "past expiry, no expiry row"),
    ("add the missing purchase", "a purchase row is missing"),
    ("records CLOSE timing", "a locked year on close timing"),
    ("is locked", "a locked year to amend"),
)


def _attention_reason(row: Dict[str, Any]) -> str:
    """Why an option-boundary row needs attention, in a few words (the
    `! ` line is short; the contract is in `tjs option-boundary`):
    a phrase for each ATTENTION action, else its first clause."""
    act = str(row.get("action") or "")
    if act.startswith("ATTENTION:"):
        act = act[len("ATTENTION:"):].strip()
    for key, phrase in _ATTENTION_PHRASES:
        if key in act:
            return phrase
    return re.split(r"; | — | until | \(the ", act, 1)[0].strip().rstrip(".")


# The keys of `tjs option-boundary --json` the option-boundary step reads
# (`_step_doc`), each row's among them (lib/option_boundary writes the three
# on every row): a row whose `action` or `attention` was renamed counted as
# no amendment and no finding, and the step said "done: no amendment
# required" (the re-read of 2026-12-05, its second review).
_OPTION_BOUNDARY_KEYS = {
    "rows": _OBJECTS, "rows.*.action": str, "rows.*.attention": bool,
    "rows.*.question": bool, "missing_books": list, "since_warning": bool}


def d_option_boundary(ctx: Ctx) -> Result:
    if not _accounts_of(ctx, "taxable"):
        return Result("option-boundary", "n/a",
                      "no non-crypto taxable account — no written options")
    if is_us(ctx.settings.country):
        return _us_expired_options(ctx)
    code, out, err = ctx.sub("option-boundary", "--json")
    if code != 0:
        # Exit 1 = no taxable book was checked ("NOT CHECKED").
        return Result("option-boundary", "blocked", _last_line(err) or f"exit {code}")
    doc = _step_doc("option-boundary", "option-boundary --json", code, out, _OPTION_BOUNDARY_KEYS)
    if not isinstance(doc, dict):
        return doc or Result("option-boundary", "blocked", f"exit {code}")
    rows = doc.get("rows") or []
    amend = sum(1 for r in rows if str(r.get("action", "")).startswith("T1-ADJ"))
    att = sum(1 for r in rows if r.get("attention"))
    if amend or att:
        parts = []
        if amend:
            parts.append(f"{amend} contract(s) require a T1-ADJ")
        if att:
            # The reason of the first flagged contract, not the list of
            # every possible one (workflow audit 2026-10).
            _why = [_attention_reason(r) for r in rows if r.get("attention")]
            _why = [w for w in _why if w]
            parts.append(f"{att} need attention"
                         + (f": {_why[0]}" if _why else "")
                         + (f" +{att - 1} more" if _why and att > 1 else ""))
        _asked = [r for r in rows if r.get("question")]
        if _asked:
            from taxjson.lib.option_boundary import question_detail
            parts.append(question_detail(_asked, ctx.year))
        return Result("option-boundary", "attention",
                      "; ".join(parts) + " — `tjs option-boundary`")
    if doc.get("missing_books"):
        return Result("option-boundary", "blocked",
                      f"no books for {', '.join(doc['missing_books'])} — run `tjs run`")
    # Flagged only where option-boundary (and the run) warned — the
    # books hold a written option: a project that writes none has no
    # premium for the default to move (audit 2026-10-22, item 10).
    if doc.get("since_warning"):
        return Result("option-boundary", "attention",
                      "option_grant_timing_since is not set in [settings] — the default "
                      "follows `year`; set it once and keep it")
    asked = [r for r in rows if r.get("question")]
    if asked:
        # Transition contracts closed this year (CA-OPT-11): the premium
        # is in this year's gain, right only if the write year's return
        # did not report it — the user's answer (a DONE mark, or the
        # setting lowered to the write year) settles it.
        from taxjson.lib.option_boundary import (project_question_rows,
                                                 question_detail)
        # Keyed as the mark records them (project_question_rows names
        # each row's account).
        keys = option_keys(project_question_rows(ctx.root, ctx.cfg,
                                                 today=ctx.today))
        return Result("option-boundary", "attention",
                      question_detail(asked, ctx.year), question=True,
                      answers=keys or option_keys(asked))
    return Result("option-boundary", "done", "no amendment required")


def d_check_dates(ctx: Ctx) -> Result:
    code, out, err = ctx.sub("check-dates", "--json")
    doc = _step_doc("check-dates", "check-dates --json", code, out,
                    {"errors": _NUMBER, "warnings": _NUMBER, "checked": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("check-dates", "blocked", _last_line(err) or f"exit {code}")
    if doc.get("errors"):
        return Result("check-dates", "attention",
                      f"{doc['errors']} impossible date(s) — `tjs check-dates`")
    if doc.get("warnings"):
        return Result("check-dates", "attention",
                      f"{doc['warnings']} unusual date(s) to review — "
                      f"`tjs check-dates`")
    return Result("check-dates", "done", f"{doc.get('checked', 0)} rows checked")


def d_renames(ctx: Ctx) -> Result:
    from taxjson.lib.renames import report
    if not has_books(ctx):
        return Result("renames", "blocked", "no work/ — run `tjs run`")
    try:
        doc = report(ctx.root, ctx.cfg)
    except ValueError as e:
        return Result("renames", "blocked", str(e))
    if doc["unresolved"]:
        return Result("renames", "attention",
                      f"{doc['unresolved']} trade(s) in an old ticker after "
                      f"its rename not declared — `tjs renames`")
    if doc.get("suggested"):
        return Result("renames", "attention",
                      f"{len(doc['suggested'])} look-alike rename(s) not "
                      f"booked — `tjs renames --pending`")
    if doc.get("unused"):
        return Result("renames", "attention",
                      f"{len(doc['unused'])} declared rename(s) book "
                      f"nothing — `tjs renames --pending`")
    return Result("renames", "done",
                  f"{len(doc['renames'])} dated rename(s); no undeclared "
                  f"late trade")


def d_journals(ctx: Ctx) -> Result:
    from taxjson.lib.journals import JournalsError, report
    if not has_books(ctx):
        return Result("journals", "blocked", "no work/ — run `tjs run`")
    try:
        doc = report(ctx.root, ctx.cfg)
    except JournalsError as e:
        return Result("journals", "blocked",
                      f"{e} — run `tjs run`")
    c = doc["counts"]
    if doc["pending"]:
        return Result("journals", "attention",
                      f"{doc['pending']} pending journal(s) between two "
                      f"listings ({c['suggested']} suggested, "
                      f"{c['refused'] - c['decided']} refused) — "
                      f"`tjs journals --pending`")
    return Result("journals", "done",
                  f"{c['joined']} journal(s) between two listings joined"
                  + (f", {c['decided']} kept apart by ticker.map"
                     if c["decided"] else ""))


def _missing_prior_lock(ctx: Ctx) -> Optional[Tuple[int, Path]]:
    """(year, path) of the close-year lock [settings] prior_year_record
    names when it is a closed year's deleted lock (backlog TJ-0272),
    else None."""
    try:
        from taxjson.lib.filed_locks import missing_prior_lock
        gone = missing_prior_lock(ctx.root, ctx.settings)
    except Exception:                                   # noqa: BLE001
        return None
    return None if gone is None else (gone[0], gone[1])


def _shell_arg(text: str) -> str:
    """`text` as one shell word (quoted only when it needs it)."""
    import shlex
    return shlex.quote(text)


# The keys of `tjs handoff --json` the handoff step reads (`_step_doc`):
# its count of problems; the lists only name them.
_HANDOFF_KEYS: Dict[str, Any] = {
    "problems": _NUMBER, "carry_unchecked": (bool, _Absent),
    **{k: (list, _Absent) for k in ("positions", "missed", "double", "timing",
                                    "boundary", "partial", "carry")}}


def d_handoff(ctx: Ctx) -> Result:
    y = ctx.year
    configured = ctx.settings.prior_year_record
    local = ctx.root / "filed" / f"{y - 1}.json"
    if not configured and not local.exists():
        return Result("handoff", "manual",
                      f"no {y - 1} record: run `tjs close-year` in the "
                      f"{y - 1} project and set [settings] prior_year_record "
                      f"to it (mark done if {y} is the first year)")
    code, out, err = ctx.sub("handoff", "--json")
    doc = _step_doc("handoff", "handoff --json", code, out, _HANDOFF_KEYS)
    if isinstance(doc, Result):
        return doc
    if doc is None:
        # The error names the problem (stale books, a missing record); the fix
        # after it ("Run `tjs run` first.") is the Next line, as d_carryover's
        # (TJ-5664).
        line, fix = _error_line(err), _last_line(err)
        detail = line or f"exit {code}"
        gone = _missing_prior_lock(ctx)
        if gone is not None:
            # The record prior_year_record names is a closed year's
            # deleted lock (TJ-0272): restore it or close that year
            # again, in ITS folder — `tjs close-year` here closes this
            # year (backlog TJ-0605).
            yr, lock = gone
            prior = _shell_arg(_PL.shown(lock.parent.parent, ctx.root))
            reclose = f"tjs -C {prior} close-year"
            return Result("handoff", "blocked", detail, cmd=reclose,
                          do=f"restore {_PL.shown(lock, ctx.root)} from git "
                             f"or a backup, or close {yr} again: "
                             f"`{reclose}`")
        return Result("handoff", "blocked", detail, do=fix if fix != line else "")
    unchecked = (f"[carryover] claimed {y - 1} could not be compared with "
                 f"the {y - 1} record: the carryover ledger could not be used")
    if doc.get("problems"):
        parts = []
        for k, label in (("positions", "opening position(s) differ"),
                         ("missed", "trade(s) settling in January missing"),
                         ("double", "sale(s) reported in both years"),
                         ("timing", "written option(s) on another premium "
                                    "timing than the closed year"),
                         ("boundary", "row(s) on different sides of "
                                      "Dec 31 in the two projects"),
                         ("partial", "the closed year's record is a "
                                    "partial-year snapshot"),
                         # Counted in `problems` too: close-year's gate
                         # listed the step with no reason (TJ-0117).
                         ("carry", f"carry-forward input(s) differ from "
                                   f"the {y - 1} record")):
            if k == "partial" and doc.get(k):
                # A record of another year than the one before (backlog
                # TJ-0555) is not a partial-year snapshot.
                gap = [i for i in doc[k] if isinstance(i, dict)
                       and i.get("record_year") is not None]
                if gap:
                    parts.append(f"the record is for "
                                 f"{gap[0]['record_year']}, not {y - 1}")
                if len(doc[k]) > len(gap):
                    parts.append(f"{len(doc[k]) - len(gap)} {label}")
                continue
            if doc.get(k):
                parts.append(f"{len(doc[k])} {label}")
        if doc.get("carry_unchecked"):
            parts.append(unchecked)
        return Result("handoff", "attention",
                      "; ".join(parts) + " — `tjs handoff`")
    if doc.get("carry_unchecked"):
        return Result("handoff", "attention",
                      f"{unchecked} — `tjs carryover`")
    return Result("handoff", "done", f"{y - 1} carried forward once")


def slip_files(root: Path) -> List[Path]:
    """The slip CSVs: every .csv (any case — `run` reads inputs case-
    insensitively, S067-21) in inputs/slips/, the documented folder. A
    file under an account folder is that account's input, never a slip
    because '1099' or 't5008' appears in its name (an account number or
    a date run matched, S067-23)."""
    slips = _PL.slips_dir(root)
    if not slips.is_dir():
        return []
    # IB's dividends report is a T5/T3 source (`tjs slip-audit`,
    # lib/ib_dividends), not a T5008 CSV.
    from taxjson.lib.ib_dividends import is_dividends_report
    return sorted((p for p in slips.iterdir()
                   if p.is_file() and not _skipped_input_name(p.name)
                   and p.suffix.lower() == ".csv"
                   and not is_dividends_report(p)),
                  key=lambda p: p.name.lower())


def _unread_slip_files(root: Path) -> List[Path]:
    slips = _PL.slips_dir(root)
    if not slips.is_dir():
        return []
    # slips.toml holds the T5/T3 slips `tjs slip-audit` reads.
    from taxjson.lib.slip_audit import SLIPS_FILE
    return sorted(p for p in slips.iterdir()
                  if p.is_file() and not _skipped_input_name(p.name)
                  and p.suffix.lower() != ".csv"
                  and p.name.lower() != SLIPS_FILE)


def _slip_mismatch_summary(rep: Optional[Dict[str, Any]], code: int, err: str) -> str:
    """The actual mismatch summary of a `reconcile-slips --json` run (the
    last text line was a generic note, not the finding), from its document
    `rep` as the step's reader gave it (`_step_doc`: read once, there);
    None, a refusal that printed none, is said by its error."""
    if isinstance(rep, dict):
        c = rep.get("counts") or {}
        parts = [f"{c.get('mismatch', 0)} mismatch",
                 f"{c.get('missing_from_computed', 0)} missing from computed",
                 f"{c.get('missing_from_slip', 0)} missing from slip"]
        if c.get("ambiguous_listing"):
            parts.append(f"{c['ambiguous_listing']} ambiguous listing")
        if c.get("unknown_proceeds"):
            parts.append(f"{c['unknown_proceeds']} with unknown short-sale "
                         f"proceeds")
        if rep.get("unreadable_rows"):
            parts.append(f"{rep['unreadable_rows']} unreadable slip row(s)")
        # Real mismatches first as the examples (R1-1).
        _rank = {"MISMATCH": 0, "AMBIGUOUS_LISTING": 1,
                 "UNKNOWN_PROCEEDS": 1,
                 "MISSING_FROM_COMPUTED": 2, "MISSING_FROM_SLIP": 3}
        bad = [f"{r.get('symbol')} {r.get('status')}"
               for r in sorted((r for r in (rep.get("rows") or [])
                                if r.get("status") in _rank),
                               key=lambda r: _rank[r.get("status")])]
        if bad:
            parts.append("e.g. " + ", ".join(bad[:3]) + (" ..." if len(bad) > 3 else ""))
        return ", ".join(parts)
    # (No document: a refusal, said by its error. Its text is never read for
    # the finding: d_t5008 reads `--json` through `_step_doc`.)
    return _last_line(err) or f"exit {code}"


def _slip_names(ctx: Ctx) -> str:
    """The slips a project's dispositions come on: T5008 in Canada; in
    the US Form 1099-B for securities and, from tax year 2025, Form
    1099-DA for a broker's digital-asset sales (US-RPT-10, A2-1149)."""
    if not is_us(ctx.settings.country):
        return "T5008"
    names = []
    if _accounts_of(ctx, "taxable"):
        names.append("1099-B")
    if _accounts_of(ctx, "crypto"):
        names.append("1099-DA" if ctx.year >= 2025 else "1099-B")
    return " / ".join(dict.fromkeys(names)) or "1099-B"


def d_t5008(ctx: Ctx) -> Result:
    slip = _slip_names(ctx)
    files = slip_files(ctx.root)
    unread = _unread_slip_files(ctx.root)
    if not files:
        return Result("t5008", "todo",
                      f"no slip file — put the broker {slip} CSVs in inputs/slips/"
                      + (f" ({', '.join(p.name for p in unread)} is not a CSV)"
                         if unread else ""))
    # ONE reconciliation over every slip file: each broker sends its
    # own slip, and each file alone reported the other brokers' sales
    # as missing from the slip (R1-207).
    code, out, err = ctx.sub("reconcile-slips", *[str(f) for f in files],
                             "--json")
    # (its verdict is the exit code, of a run that printed its document:
    # `counts` and `rows`, which the command always prints, name the
    # finding; without them, {} at exit 0 said done and a renamed `counts`
    # "0 mismatch" (TJ-5722's second review; `unreadable_rows` only when
    # the slip has such rows))
    doc = _step_doc("t5008", "reconcile-slips --json", code, out,
                    {"counts": dict, "rows": _OBJECTS,
                     "unreadable_rows": (_NUMBER, _Absent)})
    if isinstance(doc, Result):
        return doc
    problems = []
    if code != 0:
        problems.append(", ".join(f.name for f in files) + ": "
                        + _slip_mismatch_summary(doc, code, err))
    if unread:
        problems.append("not reconciled (not CSV): "
                        + ", ".join(p.name for p in unread)
                        + " — transcribe to CSV or move out of inputs/slips/")
    if problems:
        return Result("t5008", "attention", "; ".join(problems))
    return Result("t5008", "done", f"{len(files)} slip file(s) reconcile together")


def d_t5_t3(ctx: Optional[Ctx]) -> Result:
    """Canada: `tjs slip-audit` (lib/slip_audit) — done when every
    taxable account with income has a slip and every box agrees within
    the tolerance; a finding is a question answered per account by a
    DONE mark (QUESTION_STEPS); something not compared (the report's
    `not_compared`) is never done. US: compared by hand."""
    if ctx is None or is_us(ctx.settings.country):
        return Result("t5-t3", "manual", "compare the slips with the TAXABLE "
                      "line of `tjs divs-sum` / `roc-sum`"
                      + ("" if ctx is not None and is_us(
                          ctx.settings.country) else
                         "; NR4 slips by hand"))
    from taxjson.lib import slip_audit as SA
    if not has_books(ctx):
        return Result("t5-t3", "blocked", "no work/ — run `tjs run`")
    import contextlib
    import io
    try:
        # In process: the market list's notes ("... is treated as a
        # split-share corporation") are the views' to print, not the
        # checklist's.
        with contextlib.redirect_stderr(io.StringIO()):
            rep = SA.audit(ctx.root, ctx.cfg)
    except Exception as e:                              # noqa: BLE001
        return Result("t5-t3", "blocked", str(e))
    issues = rep.get("issues") or []
    # What the audit could not compare keeps the step open: an account
    # with no readable books is blocked until `tjs run` builds them;
    # a report, a slip or an IB component matched to nothing needs
    # attention a DONE mark does not answer (fix the input, or accept
    # it with --done --force). Done over them certified an account it
    # never read (backlog TJ-0305).
    nc = rep.get("not_compared") or []
    unread = [e["text"] for e in nc if e.get("kind") == "no-books"]
    if unread:
        return Result("t5-t3", "blocked", "; ".join(unread[:2]) + (
            f" (+{len(unread) - 2} more)" if len(unread) > 2 else ""))
    if nc:
        found = (f"; and {len(issues)} finding(s)" if issues else "")
        return Result("t5-t3", "attention",
                      f"{len(nc)} slip input(s) not compared, e.g. "
                      f"{nc[0]['text']}{found} — `tjs slip-audit`")
    if not rep.get("sources"):
        if not issues:
            return Result("t5-t3", "done", "no taxable income that a T5 or "
                          "T3 reports")
        return Result("t5-t3", "todo",
                      "no T5/T3 slips in inputs/slips/ — read CRA My "
                      "Account's slip PDFs (`tjs slip-audit "
                      "--import-cra <folder> --write`), type them into "
                      "inputs/slips/slips.toml (`tjs slip-audit "
                      "--template` prints one) or add IB's dividends "
                      "report (U*.YYYY.dividends.csv); NR4 slips by hand")
    if issues:
        by: Dict[str, List[str]] = {}
        for i in issues:
            by.setdefault(i["account"], []).append(i["text"])
        parts = [f"{a}: {len(t)} finding(s), e.g. {t[0]}"
                 for a, t in sorted(by.items())]
        return Result("t5-t3", "attention",
                      "; ".join(parts) + " — `tjs slip-audit`",
                      question=True, answers=SA.question_keys(rep))
    n = sum(len(g["slips"]) for a in rep["accounts"] for g in a["groups"])
    return Result("t5-t3", "done", f"{n} slip(s) agree with the books "
                  f"within {M.shown(rep['tolerance'], 2):.2f}")


def d_form_export(ctx: Ctx) -> Result:
    """The export must equal what the engine computed: form-export's totals
    against `tjs sum`'s FOR THE RETURN block (same dispositions), and
    that block's gain against the taxable accounts' realized gain."""
    st = _books_for_this_year(ctx)
    if st is not None:
        st.id = "form-export"
        return st
    code, out, err = ctx.sub("form-export", "--json")
    if code != 0:
        return Result("form-export", "blocked", _last_line(err) or f"exit {code}")
    scode, sout, serr = ctx.sub("sum", "--json")
    rep = _step_doc("form-export", "form-export --json", code, out,
                    {"form": str, "manual_reporting_required": list,
                     "readiness.issues": _OBJECTS,
                     "gain_unrounded": (_NUMBER, _Absent),
                     "section_1256_totals": (dict, _Absent),
                     "manual_proceeds": (_NUMBER, type(None), _Absent)})
    summ = _step_doc("form-export", "sum --json", scode, sout,
                     {"accounts": _OBJECTS, "filing.totals": dict})
    if isinstance(rep, Result) or isinstance(summ, Result):
        return rep if isinstance(rep, Result) else summ
    if rep is None or summ is None:
        return Result("form-export", "blocked",
                      _last_line(serr) or _last_line(err) or "could not read the reports")
    lacks = _doc_lacks("form-export", "form-export --json", rep, (
        {"part_I_totals": dict, "part_II_totals": dict, "part_I": list, "part_II": list}
        if rep["form"] == "8949" else {"totals": dict, "rows": list}))
    if lacks is not None:
        return lacks
    if rep.get("form") == "8949":
        t = {k: M.shown(sum((rep.get(p) or {}).get(k, 0.0)
                            for p in ("part_I_totals", "part_II_totals")), 2)
             for k in ("proceeds", "gain")}
        n = len(rep.get("part_I") or []) + len(rep.get("part_II") or [])
        label = "Form 8949"
    else:
        tot = rep.get("totals") or {}
        t = {"proceeds": M.shown(float(tot.get("proceeds_all", 0.0)), 2),
             "gain": M.shown(float(tot.get("gain_all", 0.0)), 2)}
        n = len(rep.get("rows") or [])
        label = "Schedule 3"
    filing = (summ.get("filing") or {}).get("totals") or {}
    problems = []
    for k in ("proceeds", "gain"):
        want = M.shown(float(filing.get(k, 0.0)), 2)
        if M.cents_apart(t[k], want) > 1:
            problems.append(f"{label} {k} {M.shown(t[k], 2):,.2f} vs FOR THE RETURN {want:,.2f}")
    taxable = {n_ for n_, a in ctx.accounts.items() if a.taxable}
    realized = M.shown(sum(float(r.get("realized") or 0.0)
                           for r in summ.get("accounts") or []
                           if r.get("account") in taxable), 2)
    # The rows are rounded to the cent one by one while the .sum rounds
    # once per account, so the residual grows like a random walk: each
    # rounding is uniform on +-0.005 (sd 0.0029), and 5 standard
    # deviations of the sum is 0.015 * sqrt(roundings). Never below the
    # old 0.05 (R1-280: 831 rows gave a 0.06 residual and a false
    # attention); a missing or doubled row is still far outside it.
    import math
    n_acct = max(1, len(taxable))
    raw = rep.get("gain_unrounded")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        # Unrounded rows vs the .sum's per-account rounding: at most half
        # a cent per account apart (R1-210; Form 8949 too, A2-1154).
        cmp_gain = float(raw)
        tol = 0.005 * n_acct + 0.01
    else:
        cmp_gain = t["gain"]
        tol = max(0.05, 0.015 * math.sqrt(n + n_acct))
    # US §1256 contracts stay off Form 8949 (Form 6781 by hand) but are
    # in the accounts' realized gain: add them back for this tie.
    s1256 = rep.get("section_1256_totals") if label == "Form 8949" else None
    if isinstance(s1256, dict):
        cmp_gain += float(s1256.get("gain") or 0.0)
    if abs(cmp_gain - realized) > tol:
        problems.append(f"{label} gain {M.shown(t['gain'], 2):,.2f} vs realized {realized:,.2f} "
                        f"in the taxable accounts' .sum")
    # Unknown-cost dispositions are not in the rows (their cost is
    # unknown) — the export is not complete until they are reported by
    # hand (audit R1-199: this step showed [x] while they were missing).
    manual = rep.get("manual_reporting_required") or []
    if manual:
        problems.append(
            f"{len(manual)} sale(s) with no purchase in your files "
            f"(unknown cost; proceeds "
            f"{M.shown(float(rep.get('manual_proceeds') or 0.0), 2):,.2f}) are not in "
            f"the {label} rows — report them by hand (form-export's "
            f"MANUAL REPORTING section)")
    # An assignment's premium the engine says is in no gain: the two
    # totals above tie, equally short of it (backlog TJ-0824).
    unc = [i for i in ((rep.get("readiness") or {}).get("issues") or [])
           if isinstance(i, dict) and i.get("kind") == "unconsumed-premium"]
    if unc:
        problems.append(
            "an option assignment's premium is in no gain (its stock leg "
            "is not in the books) — add the delivery rows, then `tjs run` "
            "(`tjs audit` names it)")
    # Compensation paid on a short still inside its 45 days: the year's
    # income moves if it is covered in time (§263(h); backlog TJ-1065).
    _open_comp = [i for i in ((rep.get("readiness") or {}).get("issues") or [])
                  if isinstance(i, dict)
                  and i.get("kind") == "compensation-not-settled"]
    if _open_comp:
        problems.append(
            f"{len(_open_comp)} dividend compensation payment(s) on a short "
            f"still inside its 45 days: not settled, the year's income "
            f"moves if it is covered in time — add the later rows, then "
            f"`tjs run` ({_open_comp[0].get('detail')})")
    # A cost or a quantity the engine's conservation check says the books
    # lost track of: the totals above tie, equally short (backlog TJ-1115).
    cons = [i for i in ((rep.get("readiness") or {}).get("issues") or [])
            if isinstance(i, dict) and i.get("kind") == "conservation"]
    if cons:
        first = str(cons[0].get("detail") or "")
        # A row only the pass across accounts, the one filed, cannot place
        # is no account's rows to audit (backlog TJ-6086), and a row the US
        # engine did not apply asks what its line says (TJ-6125): the
        # issue's own fix.
        fix = (str(cons[0].get("fix") or "")
               if FILED_PASS_ONLY in first or UNAPPLIED_SAID in first
               or COST_ROW_SAID in first
               else "`tjs audit`; check the account's rows for the symbol")
        problems.append(
            f"the books lost track of a cost or a quantity "
            f"({first.split(' — ')[0]}"
            f"{f', and {len(cons) - 1} more' if len(cons) > 1 else ''}) — {fix}")
    if problems:
        return Result("form-export", "attention", "; ".join(problems))
    return Result("form-export", "done",
                  f"{n} row(s); gain {M.shown(t['gain'], 2):,.2f} equals FOR THE RETURN and the .sum")


def _t1135_unresolved(rep: Dict[str, Any]) -> Result:
    """The t1135 step while a holding's being foreign property is open
    (its sources disagree, an option's listing and its share do, or it
    is a depositary receipt that is Canadian by its own ISIN) and
    the threshold test depends on it (`tjs t1135 --json`
    `classification_status` "unresolved"; backlog TJ-4956, TJ-4957):
    neither "file it" nor done."""
    syms = [str(s) for s in rep.get("classification_unresolved_symbols")
            or []]
    over = rep.get("over_threshold_as_counted")
    named = (', '.join(syms[:2]) + (f" +{len(syms) - 2} more"
                                    if len(syms) > 2 else "")
             if syms else "a holding")
    return Result("t1135", "attention",
                  f"the T1135 test is not resolved: {named} may "
                  f"{'not ' if over else ''}be foreign property (`tjs "
                  f"t1135` says why), and the result "
                  f"({'over' if over else 'below'} the threshold as "
                  f"counted) depends on it — add the `T1135` "
                  f"line{'s' if len(syms) > 1 else ''} `tjs t1135` names "
                  f"to ticker.map, then `tjs run`",
                  cmd="tjs t1135")


def _t1135_review(rep: Dict[str, Any]) -> Optional[Result]:
    """The t1135 step while a security's country is named for review
    (`tjs t1135 --json` `country_review`: sources that disagree, an
    ISIN prefix no country has, a depositary receipt, a suffix no
    market has): a `T1135` line settles each (backlog TJ-4957)."""
    syms = [str(s) for s in rep.get("country_review_symbols") or []]
    if not syms:
        return None
    return Result("t1135", "attention",
                  f"{len(syms)} securit{'y' if len(syms) == 1 else 'ies'} "
                  f"to review for the T1135's country: "
                  f"{', '.join(syms[:2])}"
                  f"{f' +{len(syms) - 2} more' if len(syms) > 2 else ''} — "
                  f"add the `T1135` line `tjs t1135 --details` names for "
                  f"each to ticker.map, then `tjs run`",
                  cmd="tjs t1135 --details")


def _t1135_assumed(rep: Dict[str, Any]) -> str:
    """The t1135 step's word on the securities whose country is assumed
    from their listing (no ISIN in the exports): counted in the detail,
    never a reason for attention on its own, since most Canadian
    brokers' exports carry no ISIN (backlog TJ-4957)."""
    n = len(rep.get("assumed_symbols") or [])
    if not n:
        return ""
    return (f"; {n} countr{'y' if n == 1 else 'ies'} assumed from the "
            f"listing (`tjs t1135 --details`)")


# The keys of `tjs t1135 --json` the t1135 step reads (`_step_doc`): each
# whose absence could read as "below the threshold, done", and the ones it
# names in its words.
_T1135_KEYS: Dict[str, Any] = {
    "classification_status": str, "filing_required": (bool, type(None)),
    "country_review_symbols": list, "total_settled": bool,
    "cash_not_counted": _OBJECTS, "properties": _OBJECTS, "year_complete": bool,
    "classification_unresolved_symbols": (list, _Absent),
    "over_threshold_as_counted": (bool, _Absent), "assumed_symbols": (list, _Absent),
    "cash_unknown_cost": (list, _Absent), "cash_ledger_status": (str, type(None), _Absent),
    "max_total_cost_with_closes": (int, float, type(None), _Absent),
    "filing_threshold": ((int, float), _Absent),
    "as_of": (str, type(None), _Absent)}


def d_t1135(ctx: Ctx) -> Result:
    if is_us(ctx.settings.country):
        return Result("t1135", "n/a", "US project")
    code, out, err = ctx.sub("t1135", "--json")
    rep = _step_doc("t1135", "t1135 --json", code, out, _T1135_KEYS)
    if isinstance(rep, Result):
        return rep
    if rep is None:
        # Books a full run did not build from these inputs are refused
        # (TJ-4347): the step says why, and names the run.
        if "`tjs run`" in err:
            return Result("t1135", "blocked", _error_line(err) or f"exit {code}",
                          cmd="tjs run")
        # `tjs t1135` shows the whole refusal: the `! ` line named the
        # `tjs migrate` its detail mentioned (backlog TJ-0083).
        return Result("t1135", "blocked", _last_line(err) or f"exit {code}",
                      cmd="tjs t1135")
    if rep.get("classification_status") == "unresolved":
        return _t1135_unresolved(rep)
    _rev = _t1135_review(rep)
    if rep.get("filing_required"):
        # Over the threshold the filing comes first; what is to review
        # (the country a row is under) is said beside it.
        _n = len(rep.get("country_review_symbols") or [])
        return Result("t1135", "manual",
                      "cost of foreign property exceeded the threshold — file "
                      "the T1135 (`tjs t1135` for the tables)"
                      + (f"; {_n} securit{'y' if _n == 1 else 'ies'} to "
                         f"review for the country first (`tjs t1135 "
                         f"--details`)" if _n else "")
                      + _t1135_assumed(rep))
    if _rev is not None:
        return _rev
    # The cash an account holds outside Canada (tax-logic CA-RPT-20): a
    # cost the FX-on-cash ledger v2 could not give leaves the total
    # open, so below the line is no verdict (backlog TJ-0454).
    if rep.get("total_settled") is False:
        unk = list(rep.get("cash_unknown_cost") or []) or [
            n.get("account") for n in rep.get("cash_not_counted") or []
            if n.get("unknown")]
        _open = [n for n in rep.get("cash_not_counted") or []
                 if n.get("unknown")]
        if _open and rep.get("cash_ledger_status") == "computed" \
                and not rep.get("cash_unknown_cost") and all(
                    n.get("year_end_transit") for n in _open):
            # The ledger computed; where the cash was is what is open
            # (backlog TJ-1271).
            return Result("t1135", "attention",
                          f"cash of {', '.join(map(str, unk[:2]))}"
                          f"{' ...' if len(unk) > 2 else ''} was in transit "
                          f"at the year end, and where it was held is open — "
                          f"the T1135 total is not settled",
                          cmd="tjs t1135 --details")
        return Result("t1135", "attention",
                      f"the cost of the cash in {', '.join(map(str, unk[:2]))}"
                      f"{' ...' if len(unk) > 2 else ''} is unknown (the "
                      f"FX-on-cash ledger v2 refuses) — the T1135 total is "
                      f"not settled",
                      cmd="tjs fx-cash --ledger v2")
    # A property counted at an unknown ACB: the total is understated, so
    # below the line is no verdict (`filing_required` null; TJ-4956).
    _acb = [str(r.get("symbol")) for r in rep.get("properties") or []
            if isinstance(r, dict) and r.get("unknown_acb")
            and not r.get("cash")]
    if _acb and rep.get("filing_required") is None:
        return Result("t1135", "attention",
                      f"below the CAD 100,000 threshold as costed, but the "
                      f"cost of {', '.join(_acb[:2])}"
                      f"{f' +{len(_acb) - 2} more' if len(_acb) > 2 else ''}"
                      f" is unknown — the T1135 total is not settled: add "
                      f"its purchase (an older export, or an OPENING line "
                      f"with its cost), then `tjs run`",
                      cmd="tjs find-missing-history")
    # A purchase marked CLOSE with no short in the files, left out of the
    # cost: over the threshold with it, below is no verdict (TJ-6520).
    _with = rep.get("max_total_cost_with_closes", 0)
    if _with is None or _with > rep.get("filing_threshold", _with):
        return Result("t1135", "attention",
                      "below the CAD 100,000 threshold as counted, but "
                      + ("maybe not" if _with is None else "over it")
                      + " with the purchases marked CLOSE that close nothing "
                      "in the files: add the shorts they close, or "
                      "correct their codes",
                      cmd="tjs t1135 --details")
    if rep.get("year_complete") is False or ctx.today <= date(ctx.year, 12, 31):
        # ITA 233.3 counts cost at any time up to Dec 31: below the
        # threshold mid-year is not a verdict (S051-22, S052-15).
        return Result("t1135", "todo",
                      f"below the CAD 100,000 threshold so far on these "
                      f"books (through {rep.get('as_of') or '?'}) — re-check "
                      f"after Dec 31; foreign property outside them (a "
                      f"foreign bank account, cash) is not counted"
                      + _t1135_assumed(rep),
                      actionable=False)
    # An account's Canadian dollars the books give no balance of (CA-RPT-
    # 20): yours to add before the verdict stands.
    # (Cash in transit inside the year has a balance and a cost: named by
    # `tjs t1135`, not one to add; backlog TJ-1228.)
    nc = [str(n.get("account")) for n in rep.get("cash_not_counted") or []
          if not n.get("transit")]
    if nc:
        return Result("t1135", "manual",
                      f"below the CAD 100,000 threshold on these books, but "
                      f"the cash of {', '.join(nc[:2])}"
                      f"{' ...' if len(nc) > 2 else ''} is not counted (the "
                      f"books give no balance) — add its cost by hand",
                      cmd="tjs t1135 --details")
    # The books only (S052-13, A2-0682): a foreign bank account or cash
    # outside them adds to the same threshold.
    return Result("t1135", "done",
                  "below the CAD 100,000 threshold on these books — "
                  "foreign property outside them (a foreign bank account, "
                  "cash) is not counted; add it if you hold any"
                  + _t1135_assumed(rep))


def d_carryover(ctx: Ctx) -> Result:
    code, out, err = ctx.sub("carryover", "--json")
    _cfg = getattr(ctx, "cfg", None) or {}
    claimed = bool((_cfg.get("carryover") or {}).get("claimed")) \
        if isinstance(_cfg.get("carryover"), dict) else False
    doc = _step_doc("carryover", "carryover --json", code, out,
                    {"rows": _OBJECTS, "claimed_ignored": (list, _Absent),
                     "excluded_unknown_cost": (list, _Absent),
                     "incomplete_years": (list, _Absent)})
    if isinstance(doc, Result):
        return doc
    if doc is None:
        # A refusal that printed nothing. The error names the account or the
        # books; the fix after it (the elections first, for a deferred
        # account) is the Next line (TJ-5617).
        line, fix = _error_line(err), _last_line(err)
        return Result("carryover", "blocked", line or f"exit {code}",
                      do=fix if fix != line else "")
    ignored = doc.get("claimed_ignored") or []
    if ignored:
        # A claimed line the ledger could not read is not applied: the
        # carryforward is overstated by it (S001-04).
        return Result("carryover", "attention",
                      f"{len(ignored)} claimed line(s) ignored "
                      f"(not applied): {ignored[0]}"
                      + (" ..." if len(ignored) > 1 else "")
                      + " — fix the entry")
    # (A missing base book stops `tjs carryover`, exit 2: blocked above, TJ-5617.)
    # Sales with an unknown cost left out, under close-year's own rule
    # (lib/carry_back.py). Where they can move the split it stops on, attention
    # (TJ-1436, TJ-1457). Elsewhere no figure of the lock rests on them and they
    # can be settled, so they are said and do not stop a plain close-year.
    from taxjson.lib.carry_back import (SPLIT_ATTENTION, ledger_left_out,
                                        left_out_text, split_left_out)
    from taxjson.lib.project_tables import claims_back
    us = is_us(ctx.settings.country)
    year = getattr(ctx, "year", None)   # None: no [settings] year to read to
    left = ledger_left_out(doc, year) if year is not None else None
    left_out = (f"the ledger leaves out sales with an unknown cost "
                f"({left_out_text(left)})" if left else "")
    if left and not us and claims_back(_cfg, year) \
            and split_left_out(doc, year):
        return Result("carryover", "attention",
                      f"{SPLIT_ATTENTION} {left_out} — `tjs carryover`")
    if us:
        what = ("record each year's Schedule D line 21 deduction against "
                "ordinary income as far as taxable income absorbed it "
                "(Capital Loss Carryover Worksheet line 4), not the "
                "line 6 / 14 carryover")
    else:
        what = ("record the 100% loss applied each year (line 25300 "
                "divided by the inclusion rate: x2 at 50%)")
    return Result("carryover", "manual",
                  "[carryover] claimed " + ("present" if claimed
                                            else "absent")
                  + " — " + what + (f"; {left_out}" if left_out else ""))


def d_fx_cash(ctx: Ctx) -> Result:
    """`tjs fx-cash --json` (tax-logic CA-FX-07 / US-FX-03). The
    default ledger (v1) is NOT RELIABLE: attention whenever it saw
    foreign cash move (a `--done --force` mark is the deliberate accept). The
    opt-in v2: attention with its problems when it refused; when it
    computed, attention until the user marks THAT figure reviewed (a
    DONE mark answers the year and reportable amount it saw — a changed
    figure asks again)."""
    code, out, err = ctx.sub("fx-cash", "--json")
    if code != 0:
        # The refusal's reason, not the last line of its advice; the advice's
        # `tjs run` is the Next line's (review of commit 6).
        return Result("fx-cash", "blocked", _error_line(err) or f"exit {code}",
                      cmd="tjs run" if "`tjs run`" in err else "")
    # (`reportable` and `year`: the question's key, fx_review_key)
    doc = _step_doc("fx-cash", "fx-cash --json", code, out,
                    {"ledger": str, "headline": (str, _Absent),
                     "reportable": (_NUMBER, type(None), _Absent),
                     "year": (_NUMBER, str, type(None), _Absent)})
    if not isinstance(doc, dict):
        return doc or Result("fx-cash", "blocked", f"exit {code}")
    lacks = _doc_lacks("fx-cash", "fx-cash --json", doc, {"status": str} if doc["ledger"] == "v2"
                       else {"active": bool, "overdrafts_in_year": dict})
    if lacks is not None:
        return lacks
    head = str(doc.get("headline") or "")
    if doc.get("ledger") == "v2":
        if doc.get("status") == "computed":
            key = fx_review_key(doc)
            return Result("fx-cash", "attention",
                          f"{head} — review `tjs fx-cash` and mark it "
                          f"reviewed: `tjs checklist --done fx-cash`",
                          question=True, answers=[key] if key else [],
                          do="review `tjs fx-cash`, then `tjs checklist "
                             "--done fx-cash`")
        return Result("fx-cash", "attention", head)
    if not doc.get("active", True) and not doc.get("overdrafts_in_year"):
        return Result("fx-cash", "manual", head)
    return Result("fx-cash", "attention", head)


def fx_review_key(doc: Dict[str, Any]) -> str:
    """The question a DONE mark on fx-cash answers: this year's v2
    figure, as computed."""
    rep = doc.get("reportable")
    if doc.get("ledger") != "v2" or doc.get("status") != "computed" \
            or rep is None:
        return ""
    return f"v2|{doc.get('year')}|{M.units(float(rep), 2):.2f}"


def d_fees(ctx: Ctx) -> Result:
    if is_us(ctx.settings.country):
        return Result("fees", "manual",
                      "investment interest (Form 4952) is entered by hand "
                      "from the statements' margin interest (`tjs "
                      "fees` lists commissions and fees, which are not "
                      "investment interest)")
    return Result("fees", "manual",
                  "line 22100 is entered by hand from the statements' margin "
                  "interest (`tjs fees` lists commissions and fees, which "
                  "are not carrying charges)")


def d_estimate(ctx: Ctx) -> Result:
    est = estimate_of(ctx.cfg).other_income
    first = f"[estimate] other_income {'set' if est is not None else 'unset'}"
    # [instalments] is Canada's table (CONFIG_COUNTRY; a US config
    # refuses it): a US project never hears of it (A2-0738).
    if is_us(ctx.settings.country):
        return Result("estimate", "manual",
                      f"{first}; US estimated tax payments are not "
                      f"modelled — check them yourself")
    inst = bool(ctx.cfg.get("instalments"))
    return Result("estimate", "manual",
                  f"{first}; "
                  f"[instalments] {'present' if inst else 'absent'}")


def d_amt(ctx: Ctx) -> Result:
    """`tjs amt --json`: whether AMT binds, what carryover was
    recovered and where it came from (Canada only)."""
    code, out, err = ctx.sub("amt", "--json")
    if code != 0:
        return Result("amt", "blocked", _last_line(err) or f"exit {code}")
    # (always "manual": its words say whether AMT binds, and by how much)
    doc = _step_doc("amt", "amt --json", code, out,
                    {"amt.binding": bool, "amt.headroom": (_NUMBER, _Absent),
                     "amt.excess_fed": (_NUMBER, _Absent), "carry_sources": (dict, _Absent)})
    if not isinstance(doc, dict):
        return doc or Result("amt", "blocked", f"exit {code}")
    a = doc.get("amt") or {}
    c = a.get("carryover") or {}
    src = (doc.get("carry_sources") or {}).get("amt_carryover")
    if a.get("binding"):
        # What carries forward is s.120.2(3)'s additional tax, the excess
        # only when the special foreign tax credit is the regular one
        # (backlog TJ-0626).
        _ex = float(a.get("excess_fed") or 0.0)
        _cf = float(c.get("created", a.get("carryforward", _ex)) or 0.0)
        if abs(_cf - _ex) <= 0.005:
            first = (f"AMT binds: {M.shown(_ex, 2):,.2f} federal additional tax "
                     f"carries forward 7 years")
        else:
            first = (f"AMT binds: {M.shown(_ex, 2):,.2f} federal additional tax; "
                     f"{M.shown(_cf, 2):,.2f} carries forward 7 years (s.120.2(3))")
    else:
        first = (f"AMT does not bind (regular tax over the minimum by "
                 f"{M.shown(a.get('headroom', 0.0), 2):,.2f})")
    if src:
        rest = (f"carryover {M.shown(c.get('available', 0.0), 2):,.2f} from {src}, "
                f"{M.shown(c.get('recovered_federal', 0.0), 2):,.2f} recovered "
                f"federally (line 40427)")
    else:
        rest = ("no minimum tax carryover entered — if you paid AMT in "
                "the last 7 years, put it in [estimate] amt_carryover")
    return Result("amt", "manual", f"{first}; {rest}")


def _lock_state(ctx: Ctx, sid: str) -> Optional[Result]:
    """todo when there is no lock, blocked when filed/<year>.json is
    not a readable lock (a directory, a dangling link: close-year says
    it 'already exists', A2-1146), attention when it was taken before
    the year ended (A2-0679, A2-1164). None: a lock to check."""
    lock = ctx.root / "filed" / f"{ctx.year}.json"
    if _PL.lock_missing_frozen(ctx.root, ctx.year):
        # Deleted while taxjson.toml still carries close-year's freeze
        # note: blocked, as a damaged lock is (backlog TJ-0263).
        return Result(sid, "blocked", _PL.lock_missing_text(ctx.year))
    if not lock.exists() and not lock.is_symlink():
        return Result(sid, "todo",
                      "no filed/<year>.json — `tjs close-year` after filing"
                      if sid == "filed-lock" else "no lock yet")
    try:
        doc = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        why = ("a directory" if lock.is_dir() else
               getattr(e, "strerror", None) or str(e))
        return Result(sid, "blocked",
                      f"filed/{ctx.year}.json cannot be read ({why}) — "
                      f"restore the lock from git, or remove it and "
                      f"`tjs close-year` after filing")
    from taxjson.lib.filed_locks import partial_year_note
    note = partial_year_note(doc, ctx.year)
    if note:
        return Result(sid, "attention", note)
    return None


def d_filed_lock(ctx: Ctx) -> Result:
    st = _lock_state(ctx, "filed-lock")
    if st is not None:
        return st
    # A year closed with its inputs frozen whose taxjson.toml names the
    # shared folders again: its books read them, not the frozen copy.
    # check-filed warns and exits 0, so "no drift" would hide it
    # (backlog TJ-0232).
    back = [k for k, on in ((_PL.INPUTS_KEY, _PL.shared_inputs(ctx.root)),
                            (_PL.TOBASE_KEY, _PL.shared_tobase(ctx.root)))
            if on]
    if back and _PL.frozen_year(ctx.root, ctx.year):
        return Result("filed-lock", "attention",
                      f"closed with its inputs frozen, but [settings] "
                      f"names {' and '.join(back)} again: the books no "
                      f"longer read the frozen copy — delete "
                      f"{'those lines' if len(back) > 1 else 'that line'} "
                      f"from taxjson.toml, then `tjs run`",
                      cmd="edit taxjson.toml")
    # check-filed recomputes from work/: books built before an input
    # changed (in a multi-year project, a shared input or ticker.map
    # edited while working on a later year) would say "no drift" about
    # figures the change may have moved.
    try:
        changed = inputs_changed(ctx.root, ctx.cfg)
    except Exception:                                   # noqa: BLE001
        changed = None
    if changed:
        return Result("filed-lock", "attention",
                      f"inputs changed since the last run ({changed}) — "
                      f"`tjs run` recomputes the filed year against "
                      f"filed/{ctx.year}.json")
    was = _filed_check_stamp(ctx.root)
    # Its verdict is the record this check wrote and its exit code, never
    # a word of its text (backlog TJ-5676, TJ-5720).
    code = ctx.sub("check-filed", LONG_FORM)[0]
    return _filed_lock_verdict(code, _PL.filed_check_end(ctx.root)
                               if _filed_check_stamp(ctx.root) != was else None)


def _filed_lock_verdict(code: int, end: Optional[Tuple[str, str]]) -> Result:
    """The filed-lock step by `tjs check-filed`'s exit `code` and `end`, the
    outcome and line of the record it wrote of this check (lib/
    project_layout `filed_check_end`; None when it wrote none). Only a
    drift is drift: a stop (books older than the inputs, a bad setting), a
    damaged lock or a failed recompute is no reason to amend a return or
    re-lock it (S031-21). No drift from books that are not clean
    (NOT_CONCLUSIVE, exit 0) is no "done" either: attention. With no record
    (an advisory write: a full disk, a read-only work/, none), the exit code
    alone: 1 is drift, a damaged lock or a stop, which only its text tells
    apart, so it needs attention."""
    outcome, why = end or ("", "")
    if outcome == _PL.FILED_CHECK_DRIFTED:
        return Result("filed-lock", "attention",
                      "check-filed reports drift against the lock — amend or "
                      "`close-year --force` after re-filing")
    if outcome == _PL.FILED_CHECK_NOT_CONCLUSIVE:
        # No drift from books that are not clean is no verdict (its text:
        # "an OK here is not conclusive"; TJ-5720's re-read).
        return Result("filed-lock", "attention",
                      "check-filed found no drift, but not conclusively: "
                      + (why or "the books are not clean")
                      + " — fix them, then `tjs run`")
    if code == 0 and outcome in ("", _PL.FILED_CHECK_OK):
        return Result("filed-lock", "done", "locked; no drift")
    if not outcome and code == EXIT_FAILURE:
        return Result("filed-lock", "attention",
                      "check-filed exited 1 (drift, a damaged lock or a stop) and kept no "
                      "record of which in work/ — `tjs check-filed` says which")
    return Result("filed-lock", "blocked",
                  "check-filed could not check the lock (not drift): "
                  + (why or f"it stopped with exit {code} — `tjs check-filed` says why"))


def _filed_check_stamp(root: Path) -> Optional[Tuple[int, int, int]]:
    """Which write of check-filed's record (lib/project_layout
    FILED_CHECK_STATE, replaced whole on each write: a new inode) is there
    now; None when there is none."""
    try:
        st = (Path(root) / "work" / _PL.FILED_CHECK_STATE).stat()
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def d_lock_committed(ctx: Ctx) -> Result:
    st = _lock_state(ctx, "lock-committed")
    if st is not None:
        return st
    if not _is_git_repo(ctx.root):
        # `git status filed/` fails outside a repository: the step names
        # the command that makes one, where the year's files belong (the
        # folder holding the years when they share one; like TJ-0102).
        top = _PL.multi_root(ctx.root)
        init = "git init" if top is None else "git -C .. init"
        return Result("lock-committed", "attention",
                      f"not a git repository — `{init}`, then commit "
                      f"filed/{ctx.year}.json", cmd=init,
                      do=f"`{init}`, then commit filed/{ctx.year}.json")
    refused = _git_refusal(ctx.root)
    if refused:
        return Result("lock-committed", "blocked", refused)
    ignored = _filed_ignored(ctx)
    if ignored:
        return Result("lock-committed", "attention", ignored)
    code, out = _git_status(ctx.root, "filed")
    if out.strip():
        return Result("lock-committed", "todo", "filed/ has uncommitted changes")
    return Result("lock-committed", "done", "committed")


def _filed_ignored(ctx: Ctx) -> Optional[str]:
    """Why the lock or the reports as filed (filed/<year>/) cannot be
    committed: git ignores them (an older scaffold's unanchored
    `reports/` line hides filed/<year>/reports/), naming the path and
    the .gitignore rule; None when nothing there is ignored. `git
    status` alone never lists an ignored file (backlog TJ-0147)."""
    y = ctx.year
    code, out = _git(ctx.root, "status", "--porcelain", "--ignored=matching",
                     "--ignore-submodules=all", "--",
                     f"filed/{y}.json", f"filed/{y}")
    if code != 0:
        return None
    paths = [ln[3:].strip().strip('"') for ln in out.splitlines()
             if ln.startswith("!! ")]
    if not paths:
        return None
    # The rule: `<source>:<line>:<pattern>\t<path>`.
    _c, why = _git(ctx.root, "check-ignore", "-v", "--", paths[0])
    m = re.match(r"(.*):\d+:([^\t]*)\t", why)
    src, rule = (m.group(1), m.group(2)) if m else ("", "")
    fix = ("anchor it as `/reports/`" if rule.strip("*/") == "reports"
           else "change that rule")
    more = f" (+{len(paths) - 1} more)" if len(paths) > 1 else ""
    return (f"{paths[0]}{more} is git-ignored"
            + (f" ({src}'s `{rule}`)" if rule else "")
            + f", so it is not committed — {fix}, then `git add filed/` "
              f"and commit")


def d_noa(ctx: Ctx) -> Result:
    return Result("noa", "manual", "compare the NOA, then update next year's [instalments]")


DETECTORS: Dict[str, Callable[[Ctx], Result]] = {
    "inputs-frozen": d_inputs_frozen,
    "export-coverage": d_export_coverage,
    "sheltered-inputs": d_sheltered_inputs,
    "crypto-inputs": d_crypto_inputs,
    "roc-entered": d_roc_entered,
    "inputs-committed": d_inputs_committed,
    "run-clean": d_run_clean,
    "check-dates": d_check_dates,
    "renames": d_renames,
    "journals": d_journals,
    "sanity": d_sanity,
    "missing-history": d_missing_history,
    "elections": d_elections,
    "crypto-sends": d_crypto_sends,
    "audit": d_audit,
    "wash-reviewed": d_wash_reviewed,
    "filing-positions": d_filing_positions,
    "option-boundary": d_option_boundary,
    "handoff": d_handoff,
    "t5008": d_t5008,
    "t5-t3": d_t5_t3,
    "foreign-tax": lambda ctx: Result("foreign-tax", "manual", "from the slips"),
    "form-export": d_form_export,
    "t1135": d_t1135,
    "carryover": d_carryover,
    "fx-cash": d_fx_cash,
    "fees": d_fees,
    "estimate": d_estimate,
    "amt": d_amt,
    "filed-lock": d_filed_lock,
    "lock-committed": d_lock_committed,
    "noa": d_noa,
}

# Detectors that shell out to a slow sub-command; `--quick` skips them.
SLOW = {"sanity", "missing-history", "elections", "audit", "option-boundary",
        "handoff",
        "t5008", "form-export", "t1135", "carryover", "fx-cash", "amt",
        "filed-lock"}


# -------------------------------------------------------------------- state
class StateFileError(ValueError):
    """checklist.json exists but cannot be read — never treated as empty
    (the next mark would overwrite every recorded mark and note) — or
    cannot be written. `fix`: what to do, a line of its own (empty when
    the message says it)."""

    def __init__(self, message: str = "", fix: str = "") -> None:
        super().__init__(message)
        self.fix = fix


def _state_write_error(verb: str, path: Path, e: OSError,
                       tail: str = "") -> StateFileError:
    """`cannot <verb> checklist.json: <reason>` and the fix: the folder
    named from where the command was run, with the `chmod u+w` that
    makes it writable (lib/cli_diag.cannot_write). It was the reason
    alone (backlog TJ-0218)."""
    from taxjson.lib.cli_diag import _shown_here, cannot_write
    shown = _shown_here(path)
    head, fix = cannot_write(shown, e, path)
    head = f"cannot {verb} " + head[len("cannot write "):]
    return StateFileError(head + tail, fix=fix)


def load_state(root: Path) -> Dict[str, Any]:
    p = root / STATE_FILE
    if not p.exists() and not p.is_symlink():
        return {"overrides": {}}
    try:
        # A directory or a looping symlink is not "no marks": is_file()
        # read it as absent and the marks were silently lost (A2-0789).
        doc = json.loads(p.read_text(encoding="utf-8-sig"))   # A2-0776
    except (OSError, ValueError) as e:
        # S068-07: silently empty, then overwritten by the next --done.
        why = (f"{e.strerror}" if isinstance(e, OSError) and e.strerror
               else f"{e}")
        raise StateFileError(
            f"{STATE_FILE} cannot be read ({why}) — fix it or restore it "
            f"from git; nothing was written. `tjs checklist --reset` "
            f"discards every mark.") from e
    if not isinstance(doc, dict) or not isinstance(
            doc.setdefault("overrides", {}), dict):
        raise StateFileError(f"{STATE_FILE} is not a checklist state "
                             f"file (no overrides table) — fix it or "
                             f"`tjs checklist --reset`.")
    for old, new in _SAVED_ID_MIGRATION.items():
        # A mark saved under an item's former id is the item's mark (a
        # mark under the new id wins).
        if old in doc["overrides"]:
            ov = doc["overrides"].pop(old)
            doc["overrides"].setdefault(new, ov)
    for sid, ov in doc["overrides"].items():
        # A wrong-shape entry ("elections": "x") died later on ov.get
        # in evaluate() with an AttributeError (A2-1393 / A2-1430).
        if not isinstance(ov, dict) or not isinstance(
                ov.get("status"), (str, type(None))) or not isinstance(
                ov.get("note", ""), (str, type(None))):
            raise StateFileError(
                f"{STATE_FILE}: overrides entry {sid!r} is {ov!r}, not a "
                f"{{\"status\": ..., \"note\": ...}} table — fix it, or "
                f"`tjs checklist --undo {sid}` / `--reset`.")
        if ov.get("status") == "skipped":
            # The `--skip` mark of releases before v0.35: a forced done.
            ov["status"] = "done"
            ov["forced"] = True
    return doc


def save_state(root: Path, state: Dict[str, Any], year: int) -> None:
    """Atomic: a reader never sees a half-written checklist.json. A file
    that cannot be written (a directory, a read-only project, a full
    disk) is a StateFileError line — the old file is kept and no .part
    is left behind (A2-0768 / A2-1414)."""
    state["year"] = year
    path = root / STATE_FILE
    text = json.dumps(state, indent=2, sort_keys=True) + "\n"
    if path.is_dir():
        raise StateFileError(f"cannot write {STATE_FILE}: is a directory "
                             f"— nothing was written")
    from taxjson.lib.safe_write import write_atomic
    try:
        write_atomic(path, text, suffix=f".{os.getpid()}.part")
    except OSError as e:
        raise _state_write_error("write", path, e,
                                 " — nothing was written") from None


def reset_state(root: Path) -> bool:
    """`checklist --reset`: remove checklist.json. True when there was
    one. A directory, or a project where the file cannot be removed, is
    a StateFileError line rather than a traceback (A2-1414). Under the
    state lock set_override takes: a reset between a mark's read and its
    save let the mark write the old marks back (backlog TJ-0854)."""
    path = root / STATE_FILE
    with _StateLock(root):
        if not path.exists() and not path.is_symlink():
            return False
        if path.is_dir():
            raise StateFileError(f"cannot remove {STATE_FILE}: is a "
                                 f"directory — remove it by hand")
        try:
            path.unlink()
        except OSError as e:
            raise _state_write_error("remove", path, e) from None
        return True


class _StateLock:
    """An exclusive lock around a read-modify-write of checklist.json
    (two `checklist --done` at once lost a mark or left the file
    unparseable, A2-1160) and of work/checklist_results.json (two
    `--run --only` at once each kept the other's verdict out, audit
    2026-10-24 A19). A POSIX flock on the project directory itself (no
    lock file to commit or ignore); no lock where fcntl or a directory
    descriptor is unavailable. Not re-entrant: never nest it."""

    def __init__(self, root: Path):
        self.root = root
        self.fd = None

    def __enter__(self):
        try:
            import fcntl
            self.fd = os.open(str(self.root), os.O_RDONLY)
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except (ImportError, OSError):                  # pragma: no cover
            if self.fd is not None:
                os.close(self.fd)
            self.fd = None
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            import fcntl
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
        return False


def set_override(root: Path, year: int, step: str, mark: Optional[str],
                 note: str = "", today: Optional[date] = None,
                 answers: Optional[List[str]] = None) -> bool:
    """Record (or with mark=None remove) a manual mark. Returns False when
    removing a mark that was not there (nothing changed). `answers`: the
    question keys a DONE mark answers (QUESTION_STEPS, question_answers),
    stored with it."""
    if step not in item_ids():
        raise KeyError(step)
    with _StateLock(root):
        return _set_override_locked(root, year, step, mark, note, today,
                                    answers)


# The steps whose attention is a question a DONE mark answers — for the
# questions asked when it was made (Result.answers).
QUESTION_STEPS = ("export-coverage", "option-boundary", "t5-t3",
                  "fx-cash", "crypto-sends", "missing-history")


def question_answers(root: Path, cfg: Dict[str, Any], step: str,
                     today: Optional[date] = None,
                     run: Optional[RunHelpers] = None) -> Optional[List[str]]:
    """The keys of the questions `step` asks now (Result.answers), which
    a `--done` mark records as answered; None for a step that asks
    none. Reads files only (the books of the last run). `run`: the run's
    readers (RunHelpers), which fx-cash needs."""
    if step == "export-coverage":
        from taxjson.lib import export_coverage as EC
        return sorted({g.key for g in EC.find_gaps(root, cfg, today=today)
                       if not g.info})
    if step == "crypto-sends":
        country = settings_of(cfg).country
        if not is_us(country):
            return None
        from taxjson.lib import crypto_sends as cs
        try:
            return _us_self_sends(
                cs.build_report(root, cfg, None, None, with_pool=False),
                country)
        except ValueError:
            return []
    if step == "option-boundary":
        from taxjson.lib import option_boundary as OB
        return option_keys(OB.project_question_rows(root, cfg, today=today))
    if step == "t5-t3":
        from taxjson.lib import slip_audit as SA
        if is_us(settings_of(cfg).country):
            return None
        import contextlib
        import io
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                return SA.question_keys(SA.audit(root, cfg))
        except Exception:                               # noqa: BLE001
            return []
    if step == "missing-history":
        # The rows at an unknown cost the mark says are reported by
        # hand (backlog TJ-2770), from the last run's summary (no
        # country needed: TJ-3211); the step's other findings are facts
        # to fix, never answered by a mark.
        year = settings_of(cfg).year
        if year is None:
            return []
        return unknown_cost_keys(stored_unknown_cost(Path(root), year))
    if step == "fx-cash":
        # The v2 figure the mark reviews (none for the default ledger:
        # its NOT RELIABLE finding is never answered by a mark).
        if run is None:
            raise RunHelpersMissing("question_answers('fx-cash') needs run=: pass "
                                    "cli/checklist_run.checklist_run_helpers()")
        try:
            st = run.fx_cash_status(Path(root), Path(root) / "work")
        except (SystemExit, Exception):                 # noqa: BLE001
            return []
        k = fx_review_key(st)
        return [k] if k else []
    return None


def option_keys(rows: List[Dict[str, Any]]) -> List[str]:
    """The transition question's keys: one per contract written (account,
    contract, write date)."""
    return sorted({f"{r.get('account') or ''}|{r.get('symbol') or ''}|"
                   f"{str(r.get('written') or '')[:10]}" for r in rows})


def unanswered(r: Result, ov: Dict[str, Any]) -> List[str]:
    """The question keys of `r` its DONE mark `ov` did not record (a
    mark with none recorded answers none)."""
    if not r.question or mark_kind(ov) != MARK_DONE:
        return []        # (a forced mark accepts every question)
    done = {str(k) for k in (ov.get("answers") or [])
            if isinstance(k, str)}
    return [k for k in r.answers if k not in done]


def key_text(sid: str, key: str) -> str:
    """A question key as a person reads it."""
    if sid == "export-coverage":
        from taxjson.lib.export_coverage import key_text
        return key_text(key)
    if sid == "t5-t3":
        from taxjson.lib.slip_audit import key_text as _kt
        return _kt(key)
    parts = key.split("|")
    if sid == "fx-cash" and len(parts) == 3:
        return f"the {parts[1]} ledger v2 figure {parts[2]}"
    if sid == "missing-history" and len(parts) == 6:
        # account|symbol|date|quantity|place|kind (unknown_cost_keys)
        return (f"{parts[1]} {'sold' if parts[5] == 'sale' else 'bought'} "
                f"{parts[2]} ({parts[0]}), {parts[3]} units"
                + (f", no. {int(parts[4]) + 1} that day"
                   if parts[4].isdigit() and int(parts[4]) > 0 else ""))
    return f"{parts[1]} written {parts[2]}" if len(parts) == 3 else key


def apply_override(r: Result, ov: Dict[str, Any]) -> Result:
    """Put a manual mark on a detector result: a DONE mark answers the
    question keys it recorded only — a key it did not record leaves the
    step needing attention, named in the detail."""
    kind = mark_kind(ov)
    if kind is None:
        return r
    r.override = kind
    r.note = ov.get("note") or ""
    new = unanswered(r, ov)
    if new:
        if r.own_detail is None:
            # (what the detector said, for the store: a later mark
            # answering these keys must still find the question)
            r.own_detail, r.own_question = r.detail, r.question
        r.question = False      # the mark does not answer these
        shown = ", ".join(key_text(r.id, k) for k in new[:3]) + (
            f" +{len(new) - 3} more" if len(new) > 3 else "")
        r.detail = (f"{r.detail} — not answered by the done mark of "
                    f"{ov.get('date') or '?'}: {shown}")
    if r.status in ("attention", "blocked"):
        r.finding = r.detail
    return r


def _set_override_locked(root: Path, year: int, step: str,
                         mark: Optional[str], note: str,
                         today: Optional[date],
                         answers: Optional[List[str]] = None) -> bool:
    state = load_state(root)
    if state.get("year") not in (None, year):
        # Another year's marks (a copied project, or `year` bumped):
        # evaluate() already ignores them, so a new mark must not
        # re-stamp them as this year's (R1-254).
        state = {"overrides": {}}
    if mark == "skipped":
        mark = MARK_FORCED       # the mark's name before v0.35
    if mark is None:
        if step not in state["overrides"]:
            return False
        state["overrides"].pop(step, None)
    else:
        state["overrides"][step] = {"status": "done",
                                    "date": (today or date.today()).isoformat(),
                                    "note": note}
        if mark == MARK_FORCED:
            state["overrides"][step]["forced"] = True
        if mark == "done" and answers is not None:
            state["overrides"][step]["answers"] = sorted(set(answers))
    save_state(root, state, year)
    return True


# ------------------------------------------------------------------- items
# 3: the `forced` status and mark, named `skipped` up to v0.34 (v0.35
# renamed it under 2; backlog TJ-0030).
SCHEMA_VERSION = SCHEMAS["checklist"]
GUIDE = "docs/getting-started.md"
INSTALL = 'bash -c "$(curl -fsSL https://taxjson.com/install.sh)"'

SECTIONS = ("Set up", "Get your files", "Build the books", "Fill the gaps",
            "Tidy the config", "Check", "Results", "Through the year",
            "Share safely", "Year end")

# Commands no item names, each with the reason (tests/test_checklist_items
# reads this): every other command in cli/parser._COMMAND_GROUPS must be
# named by an item.
EXCLUDED: Dict[str, str] = {
    "deploy": "retired: `tjs upgrade vX.Y.Z` puts a release on this "
              "machine",
    "promote": "development machine only: moves a release channel",
    "parser-check": "development machine only: the conformance checks on a "
                    "parser's fixtures",
    "snapshot": "optional at any step: a copy of the project, a record "
                "no step of the filing needs",
    "unclose-year": "takes back a close made by mistake: no step of the "
                    "filing needs it",
    "technicals": "market statistics of the holdings (moving averages, RSI, "
                  "ATR%, beta): no step of the filing reads them",
    "stress": "an estimate of the holdings' change for an index move (beta, "
              "Black-Scholes): no step of the filing reads it",
    "clean": "optional at any step: removes what `tjs run` wrote, which "
             "the next run (step one of the list again) builds anew",
}


@dataclass(frozen=True)
class Cmd:
    command: str
    note: str = ""
    country: Optional[str] = None       # one country's projects only


@dataclass(frozen=True)
class Item:
    """One line of the list. A check (its id in STEPS) takes its title
    from step_meta (the US wording in a US project) and, when `why` is
    empty, its why too; `section` is then STEPS' own."""
    id: str
    section: str
    title: str
    why: str
    cmds: Tuple[Cmd, ...] = ()
    how: str = ""
    do: str = ""            # the closing line's action; default: cmds[0]
    us_how: Optional[str] = None
    # A step's (not a check's: US_STEPS has those) why in a US project,
    # when the Canadian one names Canadian law ("" for none).
    us_why: Optional[str] = None

    @property
    def check(self) -> bool:
        return self.id in DETECTORS


def _check(sid: str, why: str = "", cmds: Tuple[Cmd, ...] = (),
           how: str = "", do: str = "",
           us_how: Optional[str] = None) -> Item:
    base = next(s for s in STEPS if s[0] == sid)
    return Item(sid, base[1], "", why, cmds, how, do, us_how)


_VERSION_NOTE = ("what is installed; where each channel points: `tjs "
                 "channels` (a maintainer command: `tjs help --all` lists "
                 "it)")
# The install step's upgrade (lib/versions.py upgrade_plan) and the
# channel of a new install.
_CHANNEL_NOTE = ("a new install on another channel: stable (the default), "
                 "beta or latest")
_UPGRADE = Cmd(
    "tjs upgrade",
    "the newer release of your channel, built beside the one in use and "
    "made the default (the older one stays: `tjs default vOLD` goes "
    "back); `tjs upgrade beta` follows another channel (stable, beta, "
    "latest), `tjs upgrade vX.Y.Z` goes to one release")
# The side-by-side copies (lib/versions.py), named in the install step.
_SIDE_BY_SIDE = Cmd(
    "tjs install vX.Y.Z",
    "another release beside the default, to compare with: `tjs versions` "
    "lists them, `tjs use vX.Y.Z` switches this shell, `tjs default "
    "vX.Y.Z` every shell, `tjs uninstall vX.Y.Z` removes one; `tjs "
    "compare-versions vA vB` runs two installed "
    "releases on a private copy of this project and shows what differs in "
    "the run's reports, books and exports")


def _spec(year: int, country: Optional[str]) -> List[Item]:
    """Every item, in order, before the country's commands are picked.
    `year` fills the example commands; `country` (None outside a project)
    picks the init example."""
    ctry = country or "canada"
    nxt = year + 1
    return [
        # -------------------------------------------------------- set up
        Item("install", "Set up", "Install or upgrade taxjson",
             "`tjs upgrade` upgrades: the fix for a problem you hit "
             "starts with the newest release.",
             (Cmd(INSTALL, "installs the stable release, as the default"),
              Cmd(INSTALL + " _ --channel beta", _CHANNEL_NOTE),
              _UPGRADE,
              Cmd(INSTALL + " _ --without-fetch",
                  "leave out the taxjson-fetch plugin"),
              Cmd("tjs --version", _VERSION_NOTE),
              _SIDE_BY_SIDE,
              Cmd("tjs help", "every command by group; `tjs COMMAND -h` "
                  "explains one"))),
        Item("init", "Set up", "Create the year's project",
             "One folder of exports for every year: inputs/<account>/ "
             "(each with a README.txt naming the export to download) "
             "shared by the year folders, each a complete project with "
             "its own taxjson.toml, ticker.map and holdings/.",
             (Cmd(f"tjs init --country {ctry} --year {year} ~/taxes",
                  "or --country " + ("usa" if ctry == "canada"
                                     else "canada")
                  + f"; then cd ~/taxes/{year}"),
              Cmd(f"tjs new-year {year}",
                  "the year's folder, from last year's (in the folder "
                  "holding the years)"),
              Cmd("tjs years", "the year folders and their state"))),
        Item("configure", "Set up", "Make taxjson.toml match your accounts",
             "Sheltered accounts count too: a purchase there can deny a "
             "loss in a taxable account. Crypto rows are dated in "
             "local_timezone.",
             (Cmd("tjs migrate", "an older project: moves its old map "
                  "files into ticker.map / taxjson.toml, renames manifest.json"),
              Cmd(f"tjs align --from {year - 1}", "another year's "
                  "ticker.map lines and settings that differ")),
             how="One [accounts.NAME] section per account you have "
                 "(type = \"taxable\" or \"sheltered\"; crypto = true for "
                 "Coinbase or Kraken), the others deleted; with a crypto "
                 "account, [settings] local_timezone (e.g. "
                 "\"America/Toronto\").",
             do="edit taxjson.toml"),
        # ------------------------------------------------- get your files
        _check("inputs-frozen",
               "A sale's cost comes from its purchase, which may be years "
               "back; December trades settle in January.",
               (Cmd("tjs fetch", "with the taxjson-fetch plugin "
                    "(Questrade, IBKR Flex); `tjs fetch --list` names the "
                    "fetchers"),),
               how="Download all the history each broker gives, through "
                   "January of the next year, not just the tax year, and "
                   "keep a positions report with book cost from the start "
                   f"of that history and from today. Which export per "
                   f"broker: {GUIDE}, step 3, and each folder's "
                   "README.txt.",
               do="download the exports into inputs/<account>/ (or "
                  "`tjs fetch`)"),
        _check("export-coverage",
               cmds=(Cmd("tjs run", "its Warning names a broker whose "
                         "exports stop while it holds positions"),
                     Cmd("tjs checklist --done export-coverage",
                         "the broker had no later activity: answers the "
                         "gaps shown")),
               do="download the later export (or confirm with `tjs "
                  "checklist --done export-coverage`)"),
        _check("sheltered-inputs",
               how="Each RRSP / TFSA / LIRA / RESP account's exports in "
                   "its inputs/<account>/ folder too.",
               us_how="Each IRA / Roth / 401(k) account's exports in its "
                      "inputs/<account>/ folder too.",
               do="download the sheltered accounts' exports into "
                  "inputs/<account>/"),
        _check("crypto-inputs",
               how="The Coinbase / Kraken ledgers and trade files for the "
                   "whole year in the crypto account's inputs/<account>/.",
               do="download the crypto ledgers into inputs/<account>/"),
        # ------------------------------------------------ build the books
        _check("run-clean",
               "Its closing list names what the books show is still "
               "incomplete, each with the command that fixes it.",
               (Cmd("tjs run", "every file read, reports/ written; asks "
                    "about mergers and spin-offs"),
                Cmd("tjs run --no-input", "never asks: an open election "
                    "exits 3 (next step)"),
                Cmd("tjs compare", "what moved since the run before: "
                    "figures, reports, inputs"))),
        _check("elections",
               "An account with an open election is left out of the run; "
               "a spin-off valued at $0 books no income and a $0 cost.",
               (Cmd("tjs elections --pending", "what is open, with ready "
                    "--set lines"),
                Cmd("tjs elections ACCOUNT --set ID=ELECTION", "record one"),
                Cmd("tjs spinoffs", "each spin-off's election, value and "
                    "cost; `tjs splits`: splits and consolidations"))),
        # -------------------------------------------------- fill the gaps
        _check("missing-history",
               "Exports rarely reach back to every purchase: a sale with "
               "no purchase is left out of the year, and a $0 cost "
               "overstates the gain.",
               (Cmd("tjs find-missing-history", "sales with no purchase, "
                    "$0-cost shares, and the fixes in order"),
                Cmd("tjs opening ACCOUNT FILE", "an opening balance from "
                    "a positions report at the start of your history"),
                Cmd("tjs find-missing-history --write-purchases",
                    "drafts IB purchases from the broker's cost, as .tt "
                    "lines to review"),
                Cmd("tjs find-missing-history --write-missing-history",
                    "only for what cannot be recovered"),
                Cmd("tjs find-missing-history --write-missing-history "
                    "--outside-year", "positions short in an earlier "
                    "year that do not touch this one"),
                Cmd("tjs list --negative", "the same positions in the "
                    "holdings view"))),
        Item("transfers", "Fill the gaps",
             "Shares moved in from another broker",
             "Their cost is the original purchase, not the day they "
             "arrived.",
             (Cmd("tjs transfers", "the custody moves the books leave "
                  "out"),),
             how="A transfer-in with no cost is kept out of the books: "
                 f"enter its purchase as a .tt line ({GUIDE}, 5c)."),
        Item("ticker-map", "Fill the gaps",
             "Symbol spellings and listings (ticker.map)",
             "Two spellings or listings of one security must be one "
             "position for its cost to be right.",
             (Cmd("tjs ticker-map --suggest", "the lines the last run "
                  "suggested, each with its reason, and the listing pairs "
                  "to verify (one security or two)"),
              Cmd("tjs ticker-map --suggest --write", "adds them, one by "
                  "one (--all: every line the evidence names; a pair to "
                  "verify is asked on a terminal)"))),
        Item("tobase-map", "Fill the gaps",
             "Interlisted pairs up to date (tobase.map)",
             "A TSX share and its US listing are one security: one ACB "
             "pool, one security for the superficial-loss rule.",
             (Cmd("tjs update-tobase-map", "what the installed "
                  "interlisted master adds, ends or retracts, and the pairs "
                  "that change these books", "canada"),
              Cmd("tjs update-tobase-map --write", "applies it (the "
                  "previous file kept as tobase.map.bak)", "canada")),
             # (backlog TJ-0185: the US view showed the ACB pool and the
             # superficial-loss rule)
             us_why="A US project does not read tobase.map: two listings "
             "of one share are one position only through your ticker.map "
             "lines, a transfer journal or a .tt JOURNAL line (tax-logic "
             "US-XLIST-05)."),
        _check("journals",
               "A journal the books do not pool leaves a long on one "
               "listing and a short on the other.",
               (Cmd("tjs journals --pending", "the journals not joined or "
                    "settled"),)),
        _check("renames",
               "A rename carries the position and its cost on its date; a "
               "later trade in the old ticker is another security unless "
               "ticker.map says otherwise.",
               (Cmd("tjs renames --pending", "the renames to declare or "
                    "resolve"),
                Cmd("tjs renames", "every rename with its date and "
                    "source"))),
        _check("crypto-sends",
               cmds=(Cmd("tjs crypto-sends", "the sends that did not "
                         "arrive in another of your accounts"),
                     Cmd("tjs crypto-sends ACCOUNT --set ID=self",
                         "or payment, or gift", "canada"),
                     Cmd("tjs crypto-sends ACCOUNT --set ID=self",
                         "or payment; from 2025 an external self move needs "
                         "receiving custody (a US gift cannot be booked yet)", "usa"))),
        Item("tt-lines", "Fill the gaps",
             "Anything no export holds: .tt lines",
             "The run reads a .tt file like a broker file; `tjs run "
             "--strict` refuses a line whose total is not quantity x "
             "price +/- fee.",
             (Cmd("tjs check-tt", "every .tt line read as the run reads "
                  "it, each problem named with its file and line"),
              Cmd("tjs events", "the books' rows in the same .tt format, "
                  "to copy from")),
             how="A purchase from before your downloads, a dividend from "
                 "a slip (Webull), a return of capital (ADJUST): a line "
                 "in a .tt file in inputs/<account>/ "
                 "(docs/settings.md, \".tt files\"). Non-cash fund "
                 "distributions go in [[distributions]] in "
                 "taxjson.toml."),
        _check("roc-entered",
               cmds=(Cmd("tjs roc-sum", "the year's return of capital "
                         "per security, as the books hold it"),),
               how="An ADJUST line in a .tt file, or [[distributions]] in "
                   "taxjson.toml, per fund that published one "
                   "(docs/tax-rules.md, \"Non-cash and reinvested "
                   "distributions\"); then confirm with `tjs "
                   "checklist --done roc-entered`."),
        # ------------------------------------------------ tidy the config
        Item("format", "Tidy the config", "Lay out the config files",
             "The same layout every year, so a diff of two years' "
             "projects shows only what changed; no number changes.",
             (Cmd("tjs format", "taxjson.toml as the template lays it "
                  "out: shows the diff"),
              Cmd("tjs format --write", "applies it (keeps "
                  "taxjson.toml.bak)"),
              Cmd("tjs format-map --write", "ticker.map in keyword "
                  "groups; dated events move to .tt lines (`tjs "
                  "format-map` shows the diff)"))),
        _check("inputs-committed",
               cmds=(Cmd("git status", "what is not committed yet"),),
               do="commit inputs/, taxjson.toml and ticker.map"),
        # ---------------------------------------------------------- check
        Item("tips", "Check", "Tax-efficiency tips for next year",
             "Advice on where you hold what; it changes no number of "
             "this year.",
             (Cmd("tjs tips", "e.g. a dividend payer held where its "
                  "withholding is lost"),)),
        _check("sanity",
               "Missing history in a position you still hold shows only "
               "here: the books cannot see a purchase that is not in the "
               "files.",
               (Cmd("tjs sanity", "against the positions snapshots in "
                    "the year's holdings/ and the files named in "
                    "taxjson.toml (holdings = [...])"),
                Cmd("tjs sanity ACCOUNT=FILE", "against one positions "
                    "report: an IB statement, an RBC Holdings Export or a "
                    "[[holding]] .toml"))),
        Item("edge-cases", "Check", "Trades on a boundary",
             "A trade a day either side of Dec 31, or of a loss's 30-day "
             "window, changes the year or the denial.",
             (Cmd("tjs edge-cases", "each one, with where it lands and "
                  "why"),)),
        _check("option-boundary",
               "A contract written before option_grant_timing_since and "
               "closed this year is taxed at the close: right only if the "
               "year it was written did not report its premium (ITA "
               "s.49(1)), which only you know.",
               (Cmd("tjs option-boundary", "each contract, where its "
                    "premium lands and what to do", "canada"),
                Cmd("tjs list", "the option positions: one past its "
                    "expiry needs its expiry, exercise or assignment row",
                    "usa")),
               how="If last year's return reported the premiums when "
                   "written, set option_grant_timing_since = <that year> "
                   "in [settings]; if it did not, confirm with `tjs "
                   "checklist --done option-boundary`.",
               us_how=""),
        _check("wash-reviewed",
               "A loss denied by a registered-account repurchase is "
               "gone for good: make sure each is real.",
               (Cmd("tjs wash-sales", "each loss denied this year, and "
                    "why"),
                Cmd("tjs wash-sales --explain", "with the matching "
                    "purchases"))),
        _check("filing-positions",
               cmds=(Cmd("tjs sum", "FILING POSITIONS lists each "
                         "ALLOWLOSS line with the loss it claims"),)),
        _check("check-dates",
               "A date on a closed day, or a settlement before the trade, "
               "moves a sale to the wrong rate or year.",
               (Cmd("tjs check-dates", "every date against its market's "
                    "calendar"),)),
        _check("audit",
               "The audit walks each sale from the broker row to the "
               "reported gain.",
               (Cmd("tjs audit", "every disposition traced and tied out; "
                    "`tjs audit SYMBOL`: one security"),)),
        _check("handoff",
               "A Dec 31 trade settling in January, or a dropped lot, "
               "makes a gain vanish or count twice.",
               (Cmd("tjs handoff", "this year's opening against last "
                    "year's close-year record"),),
               how="Set [settings] prior_year_record to last year's "
                   "filed/<year>.json (your first year: confirm with `tjs "
                   "checklist --done handoff`)."),
        # -------------------------------------------------------- results
        Item("sum", "Results", "Read the year's numbers",
             "`Done.` does not mean right: read them once the gaps are "
             "filled.",
             (Cmd("tjs sum", "the year's gains, ending with the lines for "
                  "your return"),
              Cmd("tjs list", "what the books hold, with book cost (`tjs "
                  "list margin 2026-04-28`: as of a date); `tjs shares`: "
                  "per symbol across accounts"))),
        Item("explore", "Results", "Look closer at any number",
             "Every figure traces back to a broker row and a stated "
             "rule.",
             (Cmd("tjs audit SYMBOL", "each gain traced to its broker "
                  "row"),
              Cmd("tjs tax-logic", "every rule taxjson applies, a bullet "
                  "each"),
              Cmd("tjs staking --details", "reward quantities, commissions, "
                  "valuation and acquisition cost; `tjs staking-sum`: "
                  "totals by exchange and coin"),
              Cmd("tjs gains", "rows; also `tjs gains-base` (as filed), `tjs trades`, "
                  "`tjs events`, `tjs divs`, `tjs dil`, `tjs roc`, `tjs fees`, `tjs leaps`"),
              Cmd("tjs divs-sum", "totals; also `tjs dil-sum`, `tjs "
                  "roc-sum`, `tjs fees-sum`, `tjs leaps-sum`, `tjs "
                  "ccd-sum`, `tjs trades-sum`, `tjs winners`, `tjs "
                  "losers`, `tjs stats`"))),
        _check("t5008",
               "The tax authority matches your return to the slips: a "
               "difference explained now is not a letter later.",
               (Cmd("tjs reconcile-slips inputs/slips/*.csv", "the T5008 "
                    "CSVs against the dispositions", "canada"),
                Cmd("tjs reconcile-slips inputs/slips/*.csv", "the 1099-B "
                    "/ 1099-DA CSVs against the dispositions", "usa"))),
        _check("t5-t3",
               "The slip is what the return reports: a box-18 "
               "capital-gains dividend, a T3's return of capital or a "
               "payment the exports missed shows up here, with the lines "
               "that fix the books.",
               (Cmd("tjs slip-audit", "the slips typed into inputs/slips/"
                    "slips.toml (`tjs slip-audit --template`) and IB's "
                    "dividends reports, box by box", "canada"),
                Cmd("tjs divs-sum", "with `tjs roc-sum`: compare the "
                    "TAXABLE lines with the 1099-DIV by hand", "usa")),
               how="Type each T5 / T3 into inputs/slips/slips.toml (or "
                   "drop IB's U*.YYYY.dividends.csv there), then run it.",
               us_how=""),
        _check("foreign-tax",
               how="Line 40500 / T2209 from the slips: T5 box 15/16, T3 "
                   "box 33/34.",
               us_how="Form 1116 from the 1099-DIV, box 7.",
               do="take the foreign tax from the slips, then `tjs "
                  "checklist --done foreign-tax`"),
        _check("form-export",
               "The export is what goes on the return; its totals must "
               "equal `tjs sum`.",
               (Cmd("tjs form-export", "the Schedule 3 rows", "canada"),
                Cmd("tjs gains-cra", "each sale in the CRA's columns", "canada"),
                Cmd("tjs form-export", "the Form 8949 rows and Schedule D",
                    "usa"),
                Cmd("tjs form-export --form txf --out gains.txf",
                    "a TurboTax import", "usa"))),
        _check("t1135",
               cmds=(Cmd("tjs t1135", "foreign property test and tables",
                         "canada"),)),
        _check("carryover",
               cmds=(Cmd("tjs carryover", "capital-loss carryforward "
                         "across years"),)),
        _check("fx-cash",
               cmds=(Cmd("tjs fx-cash", "currency gains on foreign "
                         "cash"),
                     Cmd("tjs cash", "the deposits, withdrawals and "
                         "conversions it reads, as .tt lines"))),
        _check("fees",
               cmds=(Cmd("tjs events", "lists the INTEREST rows"),),
               do="take the interest paid from the statements, then `tjs "
                  "checklist --done fees`"),
        _check("estimate",
               "A check on what you owe before you file.",
               (Cmd("tjs estimate", "tax on the year's investment income "
                    "([estimate] other_income in taxjson.toml)"),
                Cmd("tjs plot-tax", "the tax each month's income "
                    "generated, as a chart"),
                Cmd("tjs instalments", "instalments due, paid and "
                    "interest", "canada"))),
        _check("amt",
               cmds=(Cmd("tjs amt", "minimum tax, line by line",
                         "canada"),)),
        # ----------------------------------------------- through the year
        Item("trading", "Through the year", "Before you trade",
             "The loss rules look 30 days both ways: check before the "
             "trade, not after.",
             (Cmd("tjs wash-radar", "the loss windows open today"),
              Cmd("tjs buy-check SYMBOL", "would buying today cancel a "
                  "recent loss?"),
              Cmd("tjs sell-check SYMBOL", "would selling at a loss "
                  "today keep the loss?"),
              Cmd("tjs rebuy", "when each ticker sold at a loss can be "
                  "bought back"),
              Cmd("tjs harvest", "unrealized gains and losses at current "
                  "prices (looks them up)"),
              Cmd("tjs watch", "what changed since the last watch "
                  "(cron)"),
              Cmd("tjs div-estimate", "the dividends your holdings' own "
                  "history points to (planning)"),
              Cmd("tjs option-yield", "premiums, profit or loss and "
                  "yield of your option trades on an underlying "
                  "(planning)"),
              Cmd("tjs win-rates", "the win rate of your closed trades "
                  "per ticker, account, month or class"))),
        # --------------------------------------------------- share safely
        Item("redact", "Share safely", "Share a sample, never the exports",
             "For a bug report or a broker taxjson does not read yet; "
             "the redactor works from patterns, so read the copy first.",
             (Cmd("tjs redact", "copies inputs/ to inputs_redact/ with "
                  "account numbers and names replaced"),)),
        # ------------------------------------------------------- year end
        _check("filed-lock",
               "The lock is what the drift check and next year's handoff "
               "compare with.",
               (Cmd("tjs close-year", "after filing: filed/<year>.json "
                    "(commit it)"),
                Cmd("tjs check-filed", "later: recomputes filed years and "
                    "shows any drift"))),
        _check("lock-committed",
               cmds=(Cmd("git status filed/", "the lock not committed "
                         "yet"),),
               do="commit filed/<year>.json"),
        # The same commands in both layouts, each one that works there
        # (backlog TJ-0142: a single-folder project was given a
        # new-year that refuses, an align that fails and a
        # prior_year_record path that assumed the folder's name).
        Item("next-year", "Year end", "Start next year's project",
             "Next year's cost comes from this year's books.",
             (Cmd(f"tjs new-year {nxt}",
                  "one folder of exports for every year: the next year's "
                  "folder beside this one, with copies of this year's "
                  "taxjson.toml and ticker.map"),
              Cmd("tjs migrate --to-years", f"a single-folder project, "
                  f"first: makes it the year folder {year}/, its exports "
                  f"shared by every year (then `tjs new-year {nxt}`)"),
              Cmd(f"tjs align --from {year}", "later, in the new year: "
                  "the map lines and settings that differ, to bring "
                  "over")),
             how=f"With shared exports the new year reads the same "
                 f"inputs/; new-year sets its prior_year_record to this "
                 f"year's lock. A single-folder project: `tjs migrate "
                 f"--to-years` first (`--dry-run` shows the plan), then "
                 f"`tjs new-year {nxt}` in {year}/. Then `tjs handoff` "
                 f"in the new year. Keep a "
                 f"broker positions snapshot taken at (or just after) "
                 f"the year end in this year's holdings/."),
        _check("noa",
               how="Compare the Notice of Assessment with the return; "
                   "carry its net tax owing into next year's "
                   "[instalments] prior_year_net_tax.",
               us_how="",
               do="compare the NOA, then `tjs checklist --done noa`"),
    ]


def items(year: int, country: Optional[str] = None) -> List[Item]:
    """The list, in order, for a project of `country` (None outside a
    project: every command, the Canadian titles). In a project the other
    country's commands are left out, and a check gets its country's
    title, why and how."""
    from dataclasses import replace
    out = []
    us = country is not None and is_us(country)
    for it in _spec(year, country):
        if it.check:
            _id, _sec, title, _cmd, why = step_meta(it.id, country
                                                    or "canada")
            # A US project: the check's US why (or its n/a reason).
            it = replace(
                it, title=title,
                why=why if (us and it.id in US_STEPS) or not it.why
                else it.why,
                how=(it.us_how if us and it.us_how is not None
                     else it.how))
        elif us and it.us_why is not None:
            it = replace(it, why=it.us_why)
        if country:
            it = replace(it, cmds=tuple(c for c in it.cmds
                                        if c.country in (None, country)))
        out.append(it)
    return out


def item_ids() -> List[str]:
    """Every item id, in order (the same for both countries)."""
    return [it.id for it in _spec(2025, None)]


# A mark saved in checklist.json under an item's former id, read as the
# item's id (a data migration of saved marks only: the command line takes
# the current ids alone).
_SAVED_ID_MIGRATION: Dict[str, str] = {"scan": "tips"}

# The slip steps as a US project names its slips (`--done 1099-b`): the
# ids stay t5008 / t5-t3 (checklist.json, --json; backlog TJ-0185).
US_ID_ALIASES: Dict[str, str] = {"1099-b": "t5008", "1099-da": "t5008",
                                 "1099-div": "t5-t3", "1099-int": "t5-t3"}


def resolve_id(token: str) -> str:
    """A step as the command line names it — its id (`--done
    roc-entered`), its number in the list (`--done 18`) or a US slip
    alias (`--done 1099-b`, US_ID_ALIASES) — as its id. KeyError for
    none."""
    ids = item_ids()
    t = str(token).strip()
    if t in ids:
        return t
    if t.lower() in US_ID_ALIASES:
        return US_ID_ALIASES[t.lower()]
    if t.isdigit() and 1 <= int(t) <= len(ids):
        return ids[int(t) - 1]
    raise KeyError(token)


def resolve_section(token: str) -> str:
    """A section as the command line names it (`--section 4`, `--section
    "fill the gaps"`, `--section fill`: its number, its name, or a start
    of the name that fits one section, case aside) as its SECTIONS
    entry. KeyError for none, or a start that fits two."""
    t = " ".join(str(token).split()).lower()
    if t.isdigit() and 1 <= int(t) <= len(SECTIONS):
        return SECTIONS[int(t) - 1]
    exact = [sec for sec in SECTIONS if sec.lower() == t]
    if exact:
        return exact[0]
    starts = [sec for sec in SECTIONS if t and sec.lower().startswith(t)]
    if len(starts) == 1:
        return starts[0]
    raise KeyError(token)


def section_ids(section: str) -> List[str]:
    """The ids of the steps of `section` (a SECTIONS entry), in order."""
    return [it.id for it in _spec(2025, None) if it.section == section]


def section_label(section: str) -> str:
    """`4. Fill the gaps`: a section with its number."""
    return f"{SECTIONS.index(section) + 1}. {section}"


def resolve_sections(tokens: Any) -> List[str]:
    """The sections `--section 6,7` / `--section 6 --section check`
    name (each token as resolve_section reads it; comma-separated and
    repeated alike), in the list's order, each once. KeyError (the
    token) for one that is no section."""
    out: List[str] = []
    for tok in (tokens if isinstance(tokens, (list, tuple)) else [tokens]):
        for t in str(tok).split(","):
            if t.strip():
                sec = resolve_section(t.strip())
                if sec not in out:
                    out.append(sec)
    return sorted(out, key=SECTIONS.index)


def sections_label(sections: List[str]) -> str:
    """`6. Check, 7. Results`: the sections shown, each with its number."""
    return ", ".join(section_label(sec) for sec in sections)


def sections_ids(sections: List[str]) -> List[str]:
    """The ids of the steps of these sections, in the list's order."""
    return [sid for sec in sorted(sections, key=SECTIONS.index)
            for sid in section_ids(sec)]


def item_meta(sid: str, country: Optional[str]) -> Tuple[str, str, str,
                                                         str, str]:
    """(id, section, title, command, why) of any item: a check's
    step_meta, a step's own text (its first command)."""
    if sid in DETECTORS:
        return step_meta(sid, country or "canada")
    it = next(i for i in items(date.today().year - 1, country)
              if i.id == sid)
    return (it.id, it.section, it.title,
            it.cmds[0].command if it.cmds else "", it.why)


_TJS = re.compile(r"(?<![\w-])tjs ([a-z][a-z0-9-]*)")


def named_commands(year: int = 2025) -> Dict[str, List[str]]:
    """{command: [item ids naming it]} over every command, note, how and
    why text of the list (`tjs NAME`), both countries."""
    out: Dict[str, List[str]] = {}
    for it in _spec(year, None):
        texts = [it.why, it.how, it.do, it.us_how or "",
                 it.us_why or ""] \
            + [t for c in it.cmds for t in (c.command, c.note)]
        for t in texts:
            for m in _TJS.finditer(t):
                ids = out.setdefault(m.group(1), [])
                if it.id not in ids:
                    ids.append(it.id)
    return out


# ------------------------------------------------------------ step rules
def _version() -> str:
    try:
        from importlib.metadata import version
        return version("taxjson")
    except Exception:                                   # noqa: BLE001
        return "unknown"


def _load_json(p: Path) -> Optional[Dict[str, Any]]:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


class _Facts:
    """What several items read, read once: whether `tjs run` wrote
    reports, and its closing counts (reports/run_summary.json,
    lib/first_run) for this year."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        rep = ctx.reports
        self.ran = rep.is_dir() and any(rep.glob("*.sum"))
        self._summ: Any = False

    @property
    def summ(self) -> Optional[Dict[str, Any]]:
        if self._summ is False:
            from taxjson.lib import first_run as fr
            doc = (_load_json(self.ctx.reports / fr.SUMMARY_FILE)
                   if self.ran else None)
            if doc is not None and str(doc.get("year")) != str(self.ctx.year):
                doc = None
            self._summ = doc
        return self._summ

    def wait(self, sid: str) -> Result:
        """A step that reads the run's summary, before there is one."""
        from taxjson.lib import first_run as fr
        if not self.ran:
            return Result(sid, "todo", "after `tjs run`")
        return Result(sid, "todo", f"no reports/{fr.SUMMARY_FILE} for "
                      f"{self.ctx.year} — re-run `tjs run`")


def s_install(ctx: Ctx, f: _Facts) -> Result:
    return Result("install", "done", f"taxjson {_version()}")


def s_init(ctx: Ctx, f: _Facts) -> Result:
    c = ctx.settings.country
    return Result("init", "done", f"taxjson.toml for {ctx.year}"
                  + (f" ({c})" if c else ""))


def s_configure(ctx: Ctx, f: _Facts) -> Result:
    from taxjson.lib.migrate import legacy_files, legacy_message
    issues = []
    legacy = legacy_files(ctx.root)
    if legacy:
        issues.append(legacy_message(legacy))
    accounts = ctx.accounts
    if not accounts:
        issues.append("no [accounts.NAME] section")
    crypto = sorted(n for n, a in accounts.items() if a.crypto is True)
    if crypto and not ctx.settings.local_timezone:
        from taxjson.lib.timezones import timezone_typo_note
        issues.append(f"[accounts.{crypto[0]}] is a crypto account but "
                      f"[settings] has no local_timezone"
                      f"{timezone_typo_note(ctx.settings)} — set it, or "
                      f"delete the section if you have no crypto")
    if ctx.config_error and not issues:
        # Refused for another reason (a setting the country does not
        # own, ...): the loader's own message names it.
        issues.append(ctx.config_error)
    if issues:
        return Result("configure", "attention", "; ".join(issues),
                      cmd="edit taxjson.toml")
    return Result("configure", "done", ", ".join(
        f"{n} ({'crypto' if a.crypto else a.type or '?'})"
        for n, a in accounts.items()))


def s_transfers(ctx: Ctx, f: _Facts) -> Result:
    from taxjson.lib import first_run as fr
    summ = f.summ
    if summ is None:
        return f.wait("transfers")
    tn = summ.get("transfer_in_no_cost") or []
    tb = summ.get("transfer_in_book_value") or []
    # An in-kind move with a registered account the run could not value
    # is NOT booked: its deemed sale is missing from the return, and the
    # step said done (backlog TJ-0095).
    from taxjson.lib.in_kind import in_kind_unbooked
    ik = in_kind_unbooked(ctx.cache, ctx.year)
    if ik:
        syms = sorted({str(m.get("symbol")) for m in ik})
        return Result("transfers", "attention", "; ".join(
            [f"{len(ik)} in-kind move(s) NOT booked ({', '.join(syms[:3])}"
             + (f" +{len(syms) - 3} more" if len(syms) > 3 else "")
             + "): each needs an INKIND line"]
            + ([f"{len(tn)} transfer-in(s) kept out with no cost: "
                f"{fr._names(tn)}"] if tn else [])),
            cmd="tjs transfers")
    if tn:
        return Result("transfers", "attention", f"{len(tn)} transfer-in(s) "
                      f"kept out with no cost: {fr._names(tn)}")
    if tb:
        return Result("transfers", "review", f"{len(tb)} transfer-in(s) at "
                      f"the broker's book value: {fr._names(tb)} — is it "
                      f"your cost?")
    return Result("transfers", "done", "no transfer-in without its cost")


def s_ticker_map(ctx: Ctx, f: _Facts) -> Result:
    if not (f.ran and ctx.cache.is_dir()):
        return Result("ticker-map", "todo", "after `tjs run`")
    from taxjson.lib import ticker_map_suggest as TS
    offer, _skipped = TS.pending(ctx.root)
    # A listing pair the map does not answer (MAP-GAP) is a question
    # only the user can answer: one security (TOBASE) or two (DISTINCT).
    verify, _unread = TS.verify(ctx.root, offer)
    if verify:
        return Result("ticker-map", "attention",
                      f"{len(verify)} listing pair(s) to verify — one "
                      f"security (TOBASE) or two (DISTINCT): "
                      + ", ".join(f"{s.symbols[0]}/{s.symbols[1]}"
                                  for s in verify[:3])
                      + (" ..." if len(verify) > 3 else "")
                      + (f"; {len(offer)} more line(s) the last run "
                         f"suggested" if offer else ""))
    if offer:
        return Result("ticker-map", "todo", f"{len(offer)} line(s) the "
                      f"last run suggested: decide each")
    return Result("ticker-map", "done", "nothing suggested")


def s_tobase_map(ctx: Ctx, f: _Facts) -> Result:
    """Canada: tobase.map (lib/tobase_map) made from the installed
    interlisted master — older is attention; none is a step to take."""
    from taxjson.lib import tobase_map as TB
    if is_us(ctx.settings.country):
        return Result("tobase-map", "n/a", "Canada only for now (the "
                      "interlisted pairs: tax-logic US-XLIST-05)")
    try:
        master = TB.load_master()
        tob = TB.read_tobase(ctx.root)
    except (OSError, ValueError) as e:
        return Result("tobase-map", "blocked", f"could not read: {e}")
    # The file this year reads: its own, or the one every year shares.
    name = _PL.tobase_shown(ctx.root)
    if tob is None:
        # A project from before tobase.map: optional, so a step to read
        # (review), never a gap.
        return Result("tobase-map", "review", f"no tobase.map"
                      + (f" ({name})" if _PL.shared_tobase(ctx.root)
                         else "") + " — `tjs "
                      "update-tobase-map` shows the interlisted pairs "
                      "that would change these books")
    if TB.generation_key(tob.stamp or "") < TB.generation_key(
            master.generated):
        return Result("tobase-map", "attention",
                      f"{name} is from the master of "
                      f"{tob.stamp or 'an unknown date'}; this taxjson has "
                      f"the one of {master.generated} — `tjs "
                      f"update-tobase-map`")
    stale = [ln.rule for ln in tob.lines
             if ln.figi and ln.keyword == "DISTINCT"
             and not TB.is_edited(ln, master)]
    if stale:
        return Result("tobase-map", "attention",
                      f"{name} holds {len(stale)} DISTINCT line(s) an "
                      f"earlier version wrote ({TB.DISTINCT_NOT_NEEDED}) "
                      f"— `tjs update-tobase-map --write` retracts them")
    return Result("tobase-map", "done", f"{name}, from the master of "
                  f"{master.generated}")


def s_tt_lines(ctx: Ctx, f: _Facts) -> Result:
    """The .tt files, read as `tjs check-tt` reads them (lib/check_tt:
    the run's own readers, nothing written): a line the run refuses is
    attention, the first one named — the step stayed `review` while the
    last run stopped on one (backlog TJ-0032)."""
    tts = _tt_files(ctx)
    if not tts:
        return Result("tt-lines", "review", "")
    refused, warns = _tt_refusal(ctx)
    if refused:
        return Result("tt-lines", "attention", refused, cmd="tjs check-tt",
                      do=TT_REFUSED_DO)
    return Result("tt-lines", "review",
                  f"{len(tts)} .tt file(s) in inputs/, every line parses"
                  + (f" ({warns} warning(s) to look at)" if warns else ""))


# The Next line of a step that a .tt line the run refuses holds up
# (tt-lines, run-clean: backlog TJ-0032).
TT_REFUSED_DO = "fix each line `tjs check-tt` names, then `tjs run`"
# run-clean when an export parsed to nothing is its only finding.
EMPTY_PARSE_DO = ("check the file's header and date range against the "
                  "broker's download (download it again), or move it out "
                  "of inputs/<account>/; then `tjs run`")


def _tt_files(ctx: Ctx) -> List[Path]:
    """The project's .tt files, every account's."""
    return sorted(p for n in ctx.accounts
                  for p in _data_files(_PL.inputs_dir(ctx.root) / n)
                  if p.suffix.lower() == ".tt")


def _tt_refusal(ctx: Ctx) -> Tuple[str, int]:
    """("N .tt problem(s) `tjs run` refuses — <file:line>: <what>", the
    warnings) — the .tt lines read as `tjs check-tt` reads them
    (lib/check_tt: the run's own readers, nothing written); "" when the
    run refuses none."""
    from taxjson.lib import check_tt as CT
    doc = CT.check_project(ctx.root, ctx.accounts)
    errs = [p for p in doc["problems"] if p["severity"] == CT.ERROR]
    if not errs:
        return "", int(doc["warnings"] or 0)
    # The problem's first clause: its message goes on to the line as
    # written and the fix (`tjs check-tt` shows them all).
    msg = errs[0]["message"]
    cut = min((i for i in (msg.find(s) for s in (". ", ": '", " — "))
               if i > 0), default=len(msg))
    return (f"{len(errs)} .tt problem(s) `tjs run` refuses — "
            f"{errs[0]['where']}: {msg[:cut]}"
            + (" ..." if len(errs) > 1 else ""),
            int(doc["warnings"] or 0))


def s_format(ctx: Ctx, f: _Facts) -> Result:
    from taxjson.lib.config_template import format_config
    from taxjson.lib.ticker_map_format import format_map
    loose = []
    try:
        text = (ctx.root / "taxjson.toml").read_bytes().decode("utf-8-sig")
        if format_config(text).changed:
            loose.append("taxjson.toml")
    except Exception:                                   # noqa: BLE001
        loose.append("taxjson.toml")
    tm = _PL.ticker_map_path(ctx.root)
    if tm.is_file():
        try:
            res = format_map(tm.read_bytes().decode("utf-8-sig"),
                             migrate=True)
            # The map the run reads: ticker.map with its tobase.map (a
            # line there the run refuses was "laid out", backlog TJ-0250).
            from taxjson.lib.map_file import map_file_problems
            probs = list(map_file_problems(tm))
        except Exception as e:                          # noqa: BLE001
            return Result("format", "attention", f"ticker.map: {e}",
                          cmd="tjs run",
                          do="fix ticker.map, then `tjs run` (it names "
                             "the problem)")
        probs += [p for p in res.problems if p not in probs]
        if probs:
            return _map_problems(ctx, probs, set(res.problems))
        if res.changed or res.migration_pending:
            loose.append("ticker.map")
    if loose:
        return Result("format", "review", " and ".join(loose)
                      + " not in the template layout")
    return Result("format", "done", "taxjson.toml and ticker.map laid out")


def _map_problems(ctx: Ctx, probs: List[str], own: set) -> Result:
    """The format step on the map lines `tjs run` refuses (`probs`, each
    `<file>:<n>: <message>`; `own` the ones `tjs format-map` names):
    the files, the first line and what is wrong with it (backlog
    TJ-0250). The checks' loader no longer repeats them (TJ-0112)."""
    from taxjson.lib.ticker_map import mark_map_problems_said
    mark_map_problems_said(probs)
    files: List[str] = []
    for p in probs:
        m = re.match(r"(.+?):\d+: ", p)
        n = Path(m.group(1)).name if m else "ticker.map"
        if n not in files:
            files.append(n)
    files.sort(key=lambda n: n != "ticker.map")
    first = probs[0]
    m = re.match(r"((.+?):\d+): (.*)", first)
    where, msg = (m.group(1), m.group(3)) if m else ("ticker.map", first)
    if m and Path(m.group(2)).name == "tobase.map":
        # A multi-year project's years share one tobase.map: say where.
        tob = _PL.tobase_map_path(ctx.root)
        try:
            rel = os.path.relpath(tob, ctx.root)
        except ValueError:          # another drive (Windows)
            rel = str(tob)
        where = rel + where[len(m.group(2)):]
    cut = min((i for i in (msg.find(s) for s in (". ", ": '", " — "))
               if i > 0), default=len(msg))
    cmd = ("tjs format-map" if all(p in own for p in probs)
           else "tjs run")
    # The Next line: fix the line, then rebuild — the step's own `tjs
    # format` lays out taxjson.toml and fixes none of them (backlog
    # TJ-0356).
    do = (f"fix or delete the line {where}, then `tjs run`"
          if len(probs) == 1 else
          f"fix or delete the {len(probs)} lines `{cmd}` names (the "
          f"first {where}), then `tjs run`")
    return Result("format", "attention",
                  f"{len(probs)} {' and '.join(files)} problem(s) `tjs run` "
                  f"refuses — {where}: {msg[:cut]}"
                  + (" ..." if len(probs) > 1 else ""),
                  cmd=cmd, do=do)


def _review(sid: str) -> Callable[[Ctx, _Facts], Result]:
    def rule(ctx: Ctx, f: _Facts) -> Result:
        return Result(sid, "review")
    return rule


def s_next_year(ctx: Ctx, f: _Facts) -> Result:
    nxt = ctx.year + 1
    if (ctx.root.parent / str(nxt) / _PL.CONFIG).is_file() \
            and _PL.YEAR_DIR_RE.match(ctx.root.name):
        # The next year's folder is there already (`tjs new-year`).
        return Result("next-year", "done",
                      f"{nxt}/ is started — `tjs -C ../{nxt} checklist "
                      f"--run` there")
    filed = ((ctx.root / "filed" / f"{ctx.year}.json").is_file()
             or _PL.lock_missing_frozen(ctx.root, ctx.year))   # TJ-0263
    if _PL.multi_root(ctx.root) is None \
            and not _PL.year_dirs(ctx.root.parent):
        # A single-folder project: new-year refuses until it is a year
        # folder (backlog TJ-0142).
        return Result("next-year", "review",
                      ("" if filed else "after you file: ")
                      + f"this single-folder project first becomes the "
                      f"year folder {ctx.year}/ (`tjs migrate --to-years`), "
                      f"then `tjs new-year {nxt}` there",
                      cmd="tjs migrate --to-years")
    if filed:
        return Result("next-year", "review", f"start {nxt}")
    return Result("next-year", "review", "after you file")


# A check's detail while taxjson.toml is refused (Ctx.config_error).
CONFIG_FIRST = "fix the configuration first (the configure item)"


# The items no detector proves: each marked from the project's files.
STEP_RULES: Dict[str, Callable[[Ctx, _Facts], Result]] = {
    "install": s_install,
    "init": s_init,
    "configure": s_configure,
    "transfers": s_transfers,
    "ticker-map": s_ticker_map,
    "tobase-map": s_tobase_map,
    "tt-lines": s_tt_lines,
    "format": s_format,
    "tips": _review("tips"),
    "edge-cases": _review("edge-cases"),
    "sum": _review("sum"),
    "explore": _review("explore"),
    "trading": _review("trading"),
    "redact": _review("redact"),
    "next-year": s_next_year,
}


def _before_run(sid: str, ctx: Ctx, f: _Facts) -> Optional[Result]:
    """A check's state before there is anything for its detector to
    read: no export at all, no `tjs run` yet. None: run it."""
    if sid == "inputs-frozen":
        names = list(ctx.accounts)
        if names and not any(_data_files(_PL.inputs_dir(ctx.root) / n)
                             for n in names):
            return Result(sid, "todo", "no broker exports yet in "
                          + ", ".join(f"inputs/{n}/" for n in names))
    if sid == "run-clean" and not f.ran:
        return Result(sid, "todo", "no reports/ yet")
    return None


# ----------------------------------------------------------------- evaluate
QUICK_SKIPPED = "skipped by --quick (`tjs checklist --run` checks it)"
# A check blocked because the project has no books at all (no `tjs
# run` yet): one wording for every such check, so the summary's `! `
# lines group them into one (each detector words its own reason;
# backlog TJ-0178).
NO_BOOKS = "no books yet — run `tjs run`"


def _overrides(ctx: Ctx) -> Dict[str, Any]:
    """This year's marks from checklist.json (another year's, copied
    along with the project, are not this year's)."""
    state = load_state(ctx.root)
    overrides = state.get("overrides") or {}
    if state.get("year") not in (None, ctx.year) and overrides:
        return {}
    return overrides


def _not_applicable(sid: str, us: bool, has_taxable: bool
                    ) -> Optional[Result]:
    """The n/a result of a check this project has no use for (the other
    country's step, a taxable-only step with no taxable account); None
    when the check applies. Decided from taxjson.toml alone, so the
    stored verdicts never carry it."""
    if us and isinstance(US_STEPS.get(sid), str):
        return Result(sid, "n/a", US_STEPS[sid])
    if not has_taxable and sid in TAXABLE_ONLY:
        return Result(sid, "n/a", "no taxable account — nothing to report")
    return None


def _project_shape(ctx: Ctx) -> Tuple[Optional[str], bool, bool]:
    country = ctx.settings.country
    has_taxable = any(a.taxable for a in ctx.accounts.values())
    return country, is_us(country), has_taxable


# The details of the n/a a project's shape decides (_not_applicable), to
# read a store an older release wrote: such an entry is no verdict.
_SHAPE_NA_DETAILS = frozenset(
    ["no taxable account — nothing to report"]
    + [v for v in US_STEPS.values() if isinstance(v, str)])


def evaluate(ctx: Ctx, only: Optional[List[str]] = None,
             quick: bool = False,
             progress: Optional[Callable[[str, str], None]] = None,
             jobs: int = 1) -> List[Result]:
    """Every item's result, in the list's order (all, or `only` these
    ids): a check's detector, a step's rule, each with its checklist.json
    mark applied. The step rules and the fast checks run first, in
    order; then the slow checks (SLOW: each a sub-command reading the
    books), `jobs` at a time. `progress(id, command)` is called as each
    slow detector starts so a caller can say what it is waiting on — the
    audit alone can take a minute on a big book."""
    overrides = _overrides(ctx)
    country, us, has_taxable = _project_shape(ctx)
    facts = _Facts(ctx)
    slots: List[Tuple[str, Optional[Result], bool]] = []   # id, result, marked
    pending: List[str] = []
    for sid in item_ids():
        if only and sid not in only:
            continue
        if sid in STEP_RULES:
            try:
                r = STEP_RULES[sid](ctx, facts)
            except RunHelpersMissing:   # the caller's bug: never a verdict
                raise
            except Exception as e:      # an item must never take the list down
                r = Result(sid, "blocked", f"could not check: {e}")
            slots.append((sid, r, True))
            continue
        r = _not_applicable(sid, us, has_taxable)
        if r is not None:
            slots.append((sid, r, False))
            continue
        if ctx.config_error:
            # Every check reads the books through the config every
            # command refuses: none can run until configure is fixed.
            slots.append((sid, Result(sid, "blocked", CONFIG_FIRST), True))
            continue
        r = _before_run(sid, ctx, facts)
        if r is None and quick and sid in SLOW:
            r = Result(sid, "todo", QUICK_SKIPPED, actionable=False)
        if r is None:
            pending.append(sid)
        slots.append((sid, r, True))
    found = _run_detectors(ctx, pending, country, progress, jobs)
    if pending and not has_books(ctx):
        # No run yet: every check blocked for the run says so alike (by its
        # detail, or its Next line: carryover's error names the accounts).
        for sid in pending:
            r = found[sid]
            if r.status == "blocked" and "tjs run" in (_detail_cmd(r.detail),
                                                       _detail_cmd(r.do)):
                found[sid] = Result(sid, "blocked", NO_BOOKS)
    results: List[Result] = []
    for sid, r, marked in slots:
        if r is None:
            r = found[sid]
        if marked:
            apply_override(r, overrides.get(sid) or {})
        results.append(r)
    return results


def _run_detectors(ctx: Ctx, sids: List[str], country: Optional[str],
                   progress: Optional[Callable[[str, str], None]],
                   jobs: int) -> Dict[str, Result]:
    """The detectors of `sids`: the fast ones in order, then the slow
    ones `jobs` at a time (threads: each spends its time in a
    sub-command reading the books, so they overlap). A detector that
    raises is a blocked result, never the end of the list, but for a Ctx
    built without the run's readers (RunHelpersMissing: the caller's bug)."""
    def one(sid: str) -> Result:
        try:
            return DETECTORS[sid](ctx)
        except RunHelpersMissing:
            raise
        except Exception as e:      # a detector must never take the list down
            return Result(sid, "blocked", f"detector failed: {e}")

    out: Dict[str, Result] = {}
    slow = []
    for sid in sids:
        if sid in SLOW:
            slow.append(sid)
        else:
            out[sid] = one(sid)
    if jobs <= 1 or len(slow) <= 1:
        for sid in slow:
            if progress:
                progress(sid, step_meta(sid, country)[3])
            out[sid] = one(sid)
        return out
    import threading
    from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
    say = threading.Lock()
    # Set in the stopping check's own thread before its worker can take
    # the next one, so no queued check starts after a stop (the cancel
    # below comes too late for that worker).
    stop = threading.Event()

    def started(sid: str) -> Optional[Result]:
        if stop.is_set():
            return None
        if progress:
            with say:
                progress(sid, step_meta(sid, country)[3])
        try:
            return one(sid)
        except BaseException:
            stop.set()
            raise
    with ThreadPoolExecutor(max_workers=min(jobs, len(slow))) as pool:
        futures = [(sid, pool.submit(started, sid)) for sid in slow]
        try:
            wait([f for _, f in futures], return_when=FIRST_EXCEPTION)
            for _, f in futures:
                if f.done() and f.exception() is not None:
                    raise f.exception()
        except BaseException:
            # A stop (Ctrl-C, or a check that raised past its own
            # error: TJ-3205), as soon as one check stops: none still
            # queued starts; the running ones end before it goes on.
            stop.set()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        for sid, f in futures:
            out[sid] = f.result()
    return out


def default_jobs() -> int:
    """How many slow checks `--run` makes at a time without -j: the
    CPUs, at most 4 (each check is a Python process reading the books)."""
    return max(1, min(4, os.cpu_count() or 1))


# ------------------------------------------------------- stored verdicts
def _results_path(ctx: Ctx) -> Path:
    return ctx.cache / RESULTS_FILE


def _taxjson_version() -> Optional[str]:
    try:
        from importlib.metadata import version
        return version("taxjson")
    except Exception:                                   # noqa: BLE001
        return None


def _books_stamp(ctx: Ctx) -> Optional[str]:
    """When the books in work/ were last built (the run's fingerprint
    record), None when there is none: a verdict made before a run is
    stale after it."""
    rec = recorded_fingerprint(ctx.root)
    if not rec or rec[1] is None:
        return None
    when = rec[1]
    return (when.isoformat(timespec="seconds") if isinstance(when, datetime)
            else str(when))


def _stamp(when: Optional[datetime] = None) -> str:
    return (when or datetime.now()).isoformat(timespec="seconds")


def _check_only_files(ctx: Ctx) -> List[Path]:
    """The files the checks read that no book figure comes from, so
    input_fingerprint leaves them out: the positions snapshots sanity
    compares against (holdings/ and each account's `holdings =
    [...]`), the slips (inputs/slips/) and the filed-year locks
    (filed/). `tjs run` reads some of them too: the rates window the
    slips' and snapshots' dates, lib/holdings_dir `report_kind` the
    snapshots, and reports/run_summary.json's `unchecked_accounts` is
    written from the snapshots, which a holdings change leaves stale
    until the next run (backlog TJ-5386)."""
    from taxjson.lib.holdings_dir import listed_files, year_files
    # (a folder every year shares: the year's own snapshots, so another
    # year's new one leaves this year's verdict fresh)
    out = set(year_files(ctx.root)[0])
    out |= {p for p in listed_files(ctx.root, ctx.accounts) if p.is_file()}
    for folder in (_PL.slips_dir(ctx.root), ctx.root / "filed"):
        if folder.is_dir():
            out |= {p for p in folder.iterdir()
                    if p.is_file() and not _skipped_input_name(p.name)}
    return sorted(out)


def _check_key(root: Path, p: Path) -> str:
    """A check-only file's fingerprint key: its path from the project
    (a `holdings = [...]` entry is read resolved), else its path."""
    for base in (root, Path(root).resolve()):
        try:
            return p.relative_to(base).as_posix()
        except ValueError:
            continue
    return p.as_posix()


# The checklist fingerprint's entry for the taxjson.toml content no run
# reads (_PLANNING_TABLES, _PLANNING_SETTINGS, _PLANNING_ACCOUNT_KEYS)
# but the checks do: the estimate and AMT steps read [estimate].
PLANNING_CONFIG_KEY = "taxjson.toml (planning settings)"


# The [settings] keys of _PLANNING_SETTINGS that no check reads either:
# a view's alone, so setting one leaves the kept verdicts fresh too
# (tjs technicals' and tjs stress' benchmark, TJ-4975; the command logs
# kept, TJ-5366; the LEAPS views' cut-off, TJ-4983).
_VIEW_ONLY_SETTINGS = frozenset({"benchmark", "log_keep", "leaps_months"})


def _planning_config_digest(path: Path) -> Optional[str]:
    """sha256 of the part of taxjson.toml a run does not read (the
    planning tables and keys _run_config_part leaves out), canonically
    serialised; None when the file cannot be read or parsed (the run's
    own digest already names it changed)."""
    import hashlib
    try:
        doc = read_toml(path)
    except Exception:                                   # noqa: BLE001
        return None
    part: Dict[str, Any] = {k: v for k, v in doc.items()
                            if k in _PLANNING_TABLES}
    st = doc.get("settings")
    if isinstance(st, dict):
        part["settings"] = {k: v for k, v in st.items()
                            if k in _PLANNING_SETTINGS
                            and k not in _VIEW_ONLY_SETTINGS}
    accts = doc.get("accounts")
    if isinstance(accts, dict):
        part["accounts"] = {
            n: {k: v for k, v in a.items() if k in _PLANNING_ACCOUNT_KEYS}
            for n, a in accts.items() if isinstance(a, _cabc.Mapping)}
    blob = json.dumps(part, sort_keys=True, default=str).encode("utf-8")
    return "planning-settings:" + hashlib.sha256(blob).hexdigest()


# The checklist fingerprint's entry for the close-year lock [settings]
# prior_year_record names (`_prior_record_entry`).
PRIOR_RECORD_KEY = "prior_year_record lock"


def _prior_record_entry(ctx: Ctx) -> Optional[str]:
    """The lock [settings] prior_year_record names, resolved, with its
    content's hash, or `absent` (or `unreadable`): the handoff step reads
    it, and the planning digest holds only the setting's text, so a lock
    rewritten, restored or deleted since a verdict left it fresh (backlog
    TJ-5089). None when the key is unset or not a path string (the digest
    holds that)."""
    import hashlib
    import os
    from taxjson.lib.filed_locks import PriorRecordError, prior_record_setting
    try:
        p = prior_record_setting(ctx.root, ctx.settings)
    except PriorRecordError:
        return None
    if p is None:
        return None
    try:
        where = Path(os.path.relpath(p.resolve(), Path(ctx.root).resolve())).as_posix()
    except (OSError, RuntimeError, ValueError):
        where = p.as_posix()
    try:
        what = hashlib.sha256(p.read_bytes()).hexdigest()
    except FileNotFoundError:
        what = "absent"
    except OSError:
        what = "unreadable"
    return f"{where}={what}"


def checklist_fingerprint(ctx: Ctx) -> Dict[str, str]:
    """What the kept verdicts were made from, {key: sha256}: every run
    input (input_fingerprint), the files only the checks read
    (_check_only_files) — a changed holdings snapshot made no verdict
    stale before (audit 2026-10-24 A14) — the taxjson.toml settings
    only the checks read (PLANNING_CONFIG_KEY: an edited [estimate]
    other_income left the kept AMT verdict fresh; backlog TJ-0923) and
    the lock [settings] prior_year_record names, resolved, or its absence
    (PRIOR_RECORD_KEY, `_prior_record_entry`: TJ-5089)."""
    import hashlib
    out = input_fingerprint(ctx.root, ctx.cfg)
    _plan = _planning_config_digest(Path(ctx.root) / "taxjson.toml")
    if _plan is not None:
        out[PLANNING_CONFIG_KEY] = _plan
    _prior = _prior_record_entry(ctx)
    if _prior is not None:
        out[PRIOR_RECORD_KEY] = _prior
    for p in _check_only_files(ctx):
        try:
            out.setdefault(_check_key(ctx.root, p),
                           hashlib.sha256(p.read_bytes()).hexdigest())
        except OSError:
            continue
    return out


# The provenance of a kept verdict (its basis: the inputs fingerprint,
# the books' build time, the taxjson version). Each step entry names
# its basis (`basis`, an id into the document's `bases`), so a `--run
# --only ID` that refreshes one step leaves the other verdicts'
# provenance as it was: the document's single fingerprint used to be
# re-stamped on every kept verdict, and a stale one read as fresh
# (audit 2026-10-24 A01).
def _basis_now(ctx: Ctx) -> Dict[str, Any]:
    try:
        fingerprint = checklist_fingerprint(ctx)
    except Exception:                                   # noqa: BLE001
        fingerprint = {}
    return {"fingerprint": fingerprint, "books": _books_stamp(ctx),
            "version": _taxjson_version()}


def _basis_id(basis: Dict[str, Any]) -> str:
    import hashlib
    blob = json.dumps(basis, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def _bases(doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{basis id: provenance} of a results document, every step entry
    given its `basis` (an entry without one — a store an older release
    wrote — is the document's own fingerprint, books and version)."""
    raw = doc.get("bases")
    bases: Dict[str, Dict[str, Any]] = {
        k: v for k, v in (raw.items() if isinstance(raw, dict) else ())
        if isinstance(k, str) and isinstance(v, dict)}
    legacy: Optional[str] = None
    for e in (doc.get("steps") or {}).values():
        if not isinstance(e, dict):
            continue
        if isinstance(e.get("basis"), str) and e["basis"] in bases:
            continue
        if legacy is None:
            fp = doc.get("fingerprint")
            b = {"fingerprint": fp if isinstance(fp, dict) else {},
                 "books": doc.get("books"), "version": doc.get("version")}
            legacy = _basis_id(b)
            bases.setdefault(legacy, b)
        e["basis"] = legacy
    return bases


def kept_verdict(ctx: Ctx, step: str) -> Optional[Result]:
    """The step's verdict as the last `--run` kept it for this tax year
    in work/checklist_results.json, no mark applied (None: none kept).
    Another year's kept verdicts are none, as load_results shows them
    (unchecked): a `--done` was refused over a verdict the list itself
    ignored (audit 2026-10-25 diff-tooling#2)."""
    doc = _load_results_doc(ctx)
    if doc is None or doc.get("year") not in (None, ctx.year):
        return None
    e = (doc.get("steps") or {}).get(step)
    if not isinstance(e, dict) or e.get("status") not in STATUSES:
        return None
    return Result(step, e["status"], str(e.get("detail") or ""),
                  question=bool(e.get("question")),
                  answers=[str(a) for a in (e.get("answers") or [])])


def stored_status(ctx: Ctx, step: str) -> Optional[str]:
    """The status of kept_verdict (None: none kept for this year)."""
    r = kept_verdict(ctx, step)
    return r.status if r is not None else None


def finding_over_done(r: Optional[Result]) -> Optional[str]:
    """The finding a plain DONE mark would not show over on the
    detector's verdict `r` (Result.effective): "attention" or
    "blocked", where a `--done` is refused and `--done --force` records
    the forced mark; None where a DONE mark shows (no verdict, a
    passing one, or a question awaiting its answer: the mark answers
    it). Decided by the verdict's own question flag, never by the step:
    a question step's attention that asks nothing (fx-cash's NOT
    RELIABLE default ledger, option-boundary's amendment) or its
    blocked verdict is a finding like any other's (audit 2026-10-25
    first-project#1)."""
    if r is None or r.status not in FINDING_STATUSES:
        return None
    asked = r.question if r.own_question is None else r.own_question
    eff = Result(r.id, r.status, question=asked,
                 override=MARK_DONE).effective
    return eff if eff in FINDING_STATUSES else None


def _load_results_doc(ctx: Ctx) -> Optional[Dict[str, Any]]:
    p = _results_path(ctx)
    if not p.is_file():
        return None
    doc = _load_json(p)
    if not doc or doc.get("format") != RESULTS_FORMAT \
            or not isinstance(doc.get("steps"), dict):
        return None
    return doc


def save_results(ctx: Ctx, results: List[Result],
                 now: Optional[datetime] = None) -> Dict[str, Any]:
    """Store the verdicts of `results` in work/checklist_results.json,
    merged over the kept ones of the same year (a `--run --only ID` or
    `--run --quick` refreshes some steps and keeps the rest; another
    year's kept verdicts are dropped — a `year` bumped in place carried
    last year's done audit along, audit 2026-10-24 A02). Marks are not
    stored; a step the project's shape makes n/a is decided afresh on
    load and never stored (a kept n/a outlived the taxable account
    added later, A04); a step skipped by --quick keeps its stored
    verdict. Each verdict records what it was made from (its basis:
    the inputs fingerprint, the books' build time, the taxjson version
    — `bases`, _basis_now) for load_results's stale line, the kept ones
    keeping theirs (A01). The read, merge and write hold the project
    lock (_StateLock): two `--run --only` at once each kept the other's
    verdict out (A19). Returns the document written. A work/ that is a
    link leaving the project is an OSError: nothing is written through
    it (A17)."""
    from taxjson.lib.safe_write import link_outside
    target = link_outside(ctx.cache, ctx.root)
    if target is not None:
        raise OSError(f"work/ is a symlink to {target}, outside the "
                      f"project — nothing was written through it")
    ctx.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _StateLock(ctx.root):
        return _save_results_locked(ctx, results, now)


def forget_results(root: Path) -> bool:
    """Drop the verdicts kept for the project `root`
    (work/checklist_results.json), under the project lock: what they were
    made from is gone, and the list shows each step not checked until the
    next `--run`. `tjs unclose-year` does, for the year reopened and the
    years started from it: a kept "locked; no drift", or the next year's
    "carried forward once", read a lock that is no longer there (backlog
    TJ-4974). False when the file could not be removed."""
    p = Path(root) / "work" / RESULTS_FILE
    with _StateLock(Path(root)):
        try:
            p.unlink()
        except FileNotFoundError:
            return True
        except OSError:
            return False
    return True


def _save_results_locked(ctx: Ctx, results: List[Result],
                         now: Optional[datetime]) -> Dict[str, Any]:
    old = _load_results_doc(ctx)
    if old is None or old.get("year") not in (None, ctx.year):
        old = {"format": RESULTS_FORMAT, "steps": {}}
    bases = _bases(old)
    steps: Dict[str, Any] = {k: v for k, v in (old.get("steps") or {}).items()
                             if isinstance(v, dict)}
    when = _stamp(now)
    basis = _basis_now(ctx)
    bid = _basis_id(basis)
    _c, us, has_taxable = _project_shape(ctx)
    for r in results:
        if r.status == "todo" and r.detail == QUICK_SKIPPED:
            continue
        if r.status == "n/a" and _not_applicable(r.id, us, has_taxable):
            continue            # decided from taxjson.toml on every load
        steps[r.id] = {
            "status": r.status,
            "detail": r.detail if r.own_detail is None else r.own_detail,
            "question": bool(r.question if r.own_question is None
                             else r.own_question),
            "cmd": r.cmd, "do": r.do,
            "answers": list(r.answers), "actionable": bool(r.actionable),
            "checked": when, "basis": bid,
        }
        if r.problems:
            steps[r.id]["problems"] = [as_doc(p) for p in r.problems]
    bases[bid] = basis
    used = {e.get("basis") for e in steps.values()}
    doc = {"format": RESULTS_FORMAT, "year": ctx.year, "steps": steps,
           "bases": {k: v for k, v in bases.items() if k in used},
           "checked": when, "fingerprint": basis["fingerprint"],
           "books": basis["books"], "version": basis["version"]}
    from taxjson.lib.safe_write import write_atomic
    write_atomic(_results_path(ctx),
                 json.dumps(doc, indent=2, sort_keys=True) + "\n",
                 suffix=f".{os.getpid()}.part")
    return doc


def _basis_stale(basis: Dict[str, Any], now_fp: Optional[Dict[str, str]],
                 now_books: Optional[str], now_version: Optional[str]
                 ) -> List[str]:
    """What moved since a verdict with this basis was made."""
    out: List[str] = []
    before = basis.get("fingerprint")
    if now_fp is not None and isinstance(before, dict):
        changed, added, removed = fingerprint_delta(before, now_fp)
        moved = changed + added + removed
        if moved:
            shown = ", ".join(_fingerprint_name(k) for k in moved[:3])
            if len(moved) > 3:
                shown += f" +{len(moved) - 3} more"
            out.append(f"the inputs changed ({shown})")
    if (basis.get("books") or None) != now_books:
        out.append("the books were rebuilt (`tjs run`)")
    v = basis.get("version")
    if now_version and v and v != now_version:
        out.append(f"taxjson was upgraded ({v} to {now_version})")
    return out


def _stale_reasons(ctx: Ctx, doc: Dict[str, Any], sids: List[str]
                   ) -> Tuple[List[str], List[str]]:
    """(what moved since the kept verdicts of `sids` were made, the ids
    of those made before a change): the inputs or the config (the
    fingerprint), the books (a `tjs run`), taxjson itself — each
    verdict judged by its own basis (_bases). Marks are applied live,
    so a new mark is never staleness."""
    try:
        now_fp: Optional[Dict[str, str]] = checklist_fingerprint(ctx)
    except Exception:                                   # noqa: BLE001
        now_fp = None
    now_books, now_version = _books_stamp(ctx), _taxjson_version()
    bases = _bases(doc)
    steps = doc.get("steps") or {}
    reasons: List[str] = []
    stale_ids: List[str] = []
    seen: Dict[str, List[str]] = {}
    for sid in sids:
        e = steps.get(sid)
        bid = e.get("basis") if isinstance(e, dict) else None
        if not isinstance(bid, str) or bid not in bases:
            continue
        if bid not in seen:
            seen[bid] = _basis_stale(bases[bid], now_fp, now_books,
                                     now_version)
        if seen[bid]:
            stale_ids.append(sid)
            reasons += [s for s in seen[bid] if s not in reasons]
    # (the inputs, then the books, then the version, whatever the order
    # of the verdicts)
    reasons.sort(key=lambda s: (0 if s.startswith("the inputs") else
                                1 if s.startswith("the books") else 2))
    return reasons, stale_ids


def _stored_problems(sid: str, entry: Dict[str, Any]) -> Optional[List[str]]:
    """The problems a stored verdict kept (`save_results`: run-clean's,
    each `as_doc`'s object), as RunProblems; None for a verdict of
    run-clean that kept none and is not `done` (an attention verdict an
    older taxjson stored, or one that judged nothing: blocked, todo;
    backlog TJ-5890), or one that kept what is no problem's shape: what it
    found is then said by its detail only."""
    kept = entry.get("problems")
    if kept is None:
        return None if sid == "run-clean" and entry.get("status") != "done" else []
    if not isinstance(kept, list) or not all(is_doc(p) for p in kept):
        return None
    return [from_doc(p) for p in kept]


def load_results(ctx: Ctx, only: Optional[List[str]] = None,
                 doc: Optional[Dict[str, Any]] = None
                 ) -> Tuple[List[Result], RunInfo]:
    """The stored verdicts as the list (all items, or `only` these ids):
    each stored step as it was found, the marks of checklist.json
    applied as they are now, n/a decided from today's taxjson.toml, and
    a step with no stored verdict `todo` NOT_CHECKED (never the NEXT
    one). With nothing stored (no `--run` yet, or a work/ the run
    cleared) every check is NOT_CHECKED and the RunInfo says so."""
    if doc is None:
        doc = _load_results_doc(ctx)
    overrides = _overrides(ctx)
    _country, us, has_taxable = _project_shape(ctx)
    steps = (doc or {}).get("steps") or {}
    if doc is not None and doc.get("year") not in (None, ctx.year):
        steps = {}                      # another year's verdicts
    results: List[Result] = []
    times: List[str] = []
    stored: List[str] = []
    for sid in item_ids():
        if only and sid not in only:
            continue
        if sid not in STEP_RULES:
            r = _not_applicable(sid, us, has_taxable)
            if r is not None:
                results.append(r)
                continue
        e = steps.get(sid)
        if isinstance(e, dict) and isinstance(e.get("status"), str) \
                and e["status"] in STATUSES and not (
                    # A shape n/a an older release stored is no verdict
                    # of a step that applies now (audit A04).
                    e["status"] == "n/a"
                    and str(e.get("detail") or "") in _SHAPE_NA_DETAILS):
            r = Result(sid, e["status"], str(e.get("detail") or ""),
                       question=bool(e.get("question")),
                       cmd=str(e.get("cmd") or ""),
                       do=str(e.get("do") or ""),
                       answers=[str(a) for a in (e.get("answers") or [])],
                       actionable=bool(e.get("actionable", True)),
                       problems=_stored_problems(sid, e))
            stored.append(sid)
            if isinstance(e.get("checked"), str):
                times.append(e["checked"])
        else:
            r = Result(sid, "todo", NOT_CHECKED, actionable=False)
        apply_override(r, overrides.get(sid) or {})
        results.append(r)
    info = RunInfo()
    if times:
        info.checked = max(times)
        info.oldest = min(times)
        info.version = (doc or {}).get("version")
        info.stale, info.stale_steps = _stale_reasons(ctx, doc or {}, stored)
        info.stored = len(stored)
    return results, info


def fresh_info() -> RunInfo:
    """The RunInfo of verdicts made just now and not stored."""
    now = _stamp()
    return RunInfo(checked=now, oldest=now, version=_taxjson_version())


def _shown_time(iso: Optional[str]) -> str:
    """`2026-10-23T14:02:11` as `2026-10-23 14:02`."""
    if not iso:
        return "?"
    return iso[:16].replace("T", " ")


def run_info_lines(info: Optional[RunInfo], quick: bool = False) -> List[str]:
    """What the list shows about its verdicts, as paragraphs: nothing
    checked yet; or when they were made, the slow ones' older time when
    a `--run --quick` kept them, and what moved since (stale)."""
    if info is None:
        return []
    if info.never:
        return [f"Nothing checked yet: `tjs checklist --run` runs every "
                f"check (`-j N`: N slow checks at a time)."]
    line = f"Checked {_shown_time(info.checked)}"
    if info.oldest and info.oldest[:16] != (info.checked or "")[:16]:
        line += f" (the oldest verdict {_shown_time(info.oldest)})"
    if info.stale:
        part = ""
        if info.stale_steps and 0 < len(info.stale_steps) < info.stored:
            # (a `--run --only ID` refreshed some: the rest predate it)
            part = (f" ({len(info.stale_steps)} of the {info.stored} "
                    f"verdicts shown are from before)")
        line += (". Since then " + "; ".join(info.stale) + part
                 + ": `tjs checklist --run` re-checks.")
    else:
        line += "; `tjs checklist --run` re-checks."
    return [line]


def next_result(results: List[Result]) -> Optional[Result]:
    """The NEXT item: the first one to do, needing attention or blocked
    that something can be done about now; else the first one to confirm
    (manual); None when nothing is left."""
    for r in results:
        if r.effective in ("attention", "todo", "blocked") and r.actionable:
            return r
    return next((r for r in results if r.effective == "manual"), None)


_DETAIL_CMD_RE = re.compile(r"`((?:taxjson|tjs) [^`]+)`")


def _detail_cmd(detail: str) -> str:
    """The `tjs ...` command a result's detail names (the last one),
    as the summary prints commands (`tjs`), else ""."""
    found = _DETAIL_CMD_RE.findall(str(detail or ""))
    if not found:
        return ""
    cmd = found[-1].strip()
    return "tjs " + cmd[len("taxjson "):] if cmd.startswith("taxjson ") \
        else cmd


def _do(it: Item, r: Optional[Result] = None,
        inputs_label: str = "inputs") -> str:
    """What the closing line tells the user to do for item `it`. A
    blocked result whose detail names the command that unblocks it
    ("run `tjs run`") says that, not the item's standing advice
    (2026-10 workflow audit: the first checklist said "download the
    exports" while its own detector asked for a run). `inputs_label`:
    the exports folder as the project sees it (`../inputs` when every
    year shares one).

    A finding needing attention (or blocked) names what fixes IT, as its
    `! ` line does: the result's own `do`, else its own command, else
    — an item with no standing advice — the command its detail names.
    The item's first command was the Next line over a finding it does
    not touch: `tjs format` for a tobase.map line the run refuses
    (backlog TJ-0356)."""
    if r is not None and r.effective == "manual":
        return f"confirm it, then `tjs checklist --done {it.id}`"
    finding = r is not None and r.effective in ("blocked", "attention")
    if finding and r.do:
        return r.do
    if r is not None and r.detail and (
            (r.effective == "blocked" and _detail_cmd(r.detail))
            or (finding and r.cmd == "-")):
        # (cmd "-": the detail is the whole fix, an attention's too —
        # inputs-committed outside any git repository)
        return " ".join(str(r.detail).split())
    own = (r.cmd or ("" if it.do else _detail_cmd(r.detail))) \
        if finding else ""
    if own:
        return f"`{own}`" if _RUNNABLE_RE.match(own) else own
    if it.do:
        return it.do.replace("inputs/<account>/",
                             f"{inputs_label}/<account>/")
    return f"`{it.cmds[0].command}`" if it.cmds else it.title


# A result's `cmd` that is a command to type (quoted in the Next line),
# not an instruction ("edit taxjson.toml").
_RUNNABLE_RE = re.compile(r"(?:tjs|taxjson|git) ")


def stderr_progress(sid: str, cmd: str) -> None:
    """Default progress line: what is being checked, on stderr so that
    `--json` stdout stays machine-readable. Shown to a person it is a
    step (`==> Checking sanity (tjs sanity)`, docs/output-style.md,
    The run's console); captured (width 0), the old line."""
    from taxjson.lib import out
    if out.width(sys.stderr) > 0:
        out.show(out.wrap(f"==> Checking {sid} ({cmd})", None, "", "",
                          stream=sys.stderr), sys.stderr)
        sys.stderr.flush()
        return
    print(f"  checking {sid} ({cmd}) ...", file=sys.stderr, flush=True)


def once_progress() -> Callable[[str, str], None]:
    """The default view's progress: shown to a person, ONE step before
    the first slow check (`==> Running the checks' commands ...`), not a
    step per check (`--all` keeps those); captured (width 0), the
    stderr_progress lines."""
    from taxjson.lib import out
    shown = []

    def progress(sid: str, cmd: str) -> None:
        if out.width(sys.stderr) <= 0:
            stderr_progress(sid, cmd)
            return
        if not shown:
            shown.append(sid)
            out.show(out.wrap("==> Running the checks' commands (sanity, "
                              "audit, ...: a minute on a big book)", None,
                              "", "", stream=sys.stderr), sys.stderr)
            sys.stderr.flush()
    return progress


# ------------------------------------------------------------------ output
def _project_cmds(it: Item, root: Optional[Path], year: int) -> Item:
    """Item `it` as it applies in the project at `root`. The configure
    step's commands: `tjs migrate` only beside its old map files (or an
    account's elections under their old name, manifest.json), `tjs
    align --from` only with another year's project beside it (from the
    latest earlier one) — a first project's step offered both, and each
    failed (backlog TJ-0034). The explore step's `tjs staking` only with
    a crypto account (TJ-0289). The inputs-frozen step of a filed year:
    its exports are the ones filed, so no download and no `tjs fetch`
    (TJ-0264, as its detector says since TJ-0143). The handoff step's
    advice once [settings] prior_year_record is set: not to set it
    (TJ-0605). Another item, or no project: as it is."""
    from dataclasses import replace
    if root is None:
        return it
    if it.id == "handoff":
        if it.how and _prior_record_set(root):
            return replace(it, how=HANDOFF_SET_HOW)
        return it
    if it.id == "explore":
        crypto = _crypto_configured(root)
        if crypto is False:
            return replace(it, cmds=tuple(
                c for c in it.cmds if not c.command.startswith("tjs staking")))
        return it
    if it.id == "inputs-frozen":
        if _year_filed(root, year):
            return replace(it, how=FROZEN_INPUTS_HOW, cmds=FROZEN_INPUTS_CMDS,
                           do=FROZEN_INPUTS_DO)
        return it
    if it.id != "configure":
        return it
    from taxjson.lib.migrate import legacy_files
    top = _PL.multi_root(root)
    here = Path(root).resolve()
    others = [y for y, d in (_PL.year_dirs(top) if top else ())
              if d.resolve() != here]
    earlier = [y for y in others if y < year]
    src = max(earlier) if earlier else min(others, default=None)
    cmds = []
    _accts = _PL.read_config_soft(root).get("accounts")
    old_elections = _PL.old_elections_problem(
        root, list(_accts) if isinstance(_accts, dict) else [])
    for c in it.cmds:
        if c.command == "tjs migrate" and not legacy_files(root, True) \
                and old_elections is None:
            continue
        if c.command.startswith("tjs align --from "):
            if src is None:
                continue
            c = replace(c, command=f"tjs align --from {src}")
        cmds.append(c)
    return replace(it, cmds=tuple(cmds))


# The inputs-frozen step of a filed year (_project_cmds, backlog TJ-0264).
FROZEN_INPUTS_HOW = ("Filed: the books are the exports as they were at "
                     "close-year; an export added now is an amendment.")
FROZEN_INPUTS_CMDS = (Cmd("tjs check-filed", "recomputes the filed year "
                          "from its inputs and shows any drift"),)
FROZEN_INPUTS_DO = "`tjs check-filed` (the year is filed)"


# The handoff step's advice once [settings] prior_year_record is set
# (_project_cmds): its standing advice says to set it (backlog TJ-0605).
HANDOFF_SET_HOW = ("`tjs handoff` compares this year's opening with the "
                   "close-year record [settings] prior_year_record names. "
                   "If that record is gone, restore it from git or a "
                   "backup, or run `tjs close-year` again in last year's "
                   "project.")


def _prior_record_set(root: Path) -> bool:
    """taxjson.toml at `root` sets [settings] prior_year_record."""
    try:
        doc = read_toml((Path(root) / _PL.CONFIG))
    except Exception:                                   # noqa: BLE001
        return False
    table = doc.get("settings") if isinstance(doc, dict) else None
    return isinstance(table, dict)\
        and bool(table.get("prior_year_record"))


def _crypto_configured(root: Path) -> Optional[bool]:
    """Whether taxjson.toml at `root` configures a crypto account (None:
    it cannot be read)."""
    try:
        doc = read_toml((Path(root) / _PL.CONFIG))
    except Exception:                                   # noqa: BLE001
        return None
    accounts = doc.get("accounts") if isinstance(doc, dict) else None
    if not isinstance(accounts, dict):
        return None
    return any(a.crypto for a in typed_accounts(accounts).values())


def _cmd_lines(it: Item, w: int, lead: str, country: Optional[str]
               ) -> List[str]:
    """Each command on its own line, never wrapped, its note after
    `  # ` when it fits, else wrapped on the lines under it."""
    from taxjson.lib.out import printable, wrap

    def shown(c: Cmd) -> str:
        # Outside a project a one-country command says whose it is, as
        # the help page marks it.
        if c.country and not country:
            who = "Canada" if c.country == "canada" else "USA"
            return f"({who}) {c.note}"
        return c.note
    col = max((len(c.command) for c in it.cmds if len(c.command) <= 44),
              default=0)
    out: List[str] = []
    for c in it.cmds:
        note = shown(c)
        cmd = printable(c.command) if w > 0 else c.command
        line = f"{lead}{cmd.ljust(col)}  # {note}" if note else lead + cmd
        if not note or w <= 0 or len(line) <= w:
            out.append(line.rstrip())
            continue
        out.append(lead + cmd)
        out.extend(wrap(f"# {note}", w, lead + "  ", lead + "    "))
    return out


def counts(results: List[Result]) -> Dict[str, int]:
    """{effective status: how many items}, every status in STATUSES."""
    return {s: sum(1 for r in results if r.effective == s) for s in STATUSES}


def _inputs_label(root: Optional[Path]) -> str:
    """The exports folder as the project sees it (`../inputs` when
    every year shares one), for the closing line."""
    if root is None:
        return "inputs"
    try:
        return _PL.shown(_PL.inputs_dir(root), root)
    except Exception:                               # noqa: BLE001
        return "inputs"


def _title(year: int, country: str, quick: bool, scope: str,
           results: List[Result]) -> str:
    """`CHECKLIST — tax year 2025 (canada) — 4. Fill the gaps: 5/9
    done`: the heading of every view (`scope`: the section shown, or
    the one step, when not the whole list)."""
    c = counts(results)
    total = len(results) - c["n/a"]
    done = c["done"] + c["forced"]
    return (f"CHECKLIST — tax year {year} ({country})"
            f"{' — quick' if quick else ''}"
            f"{' — ' + scope if scope else ''}: {done}/{total} done")


def render(results: List[Result], year: int, country: str,
           quick: bool = False, width_: Optional[int] = None,
           show_all: bool = False, root: Optional[Path] = None,
           info: Optional[RunInfo] = None, scope: str = "",
           whole: Optional[List[Result]] = None) -> str:
    """The default view, in the house layout (docs/output-style.md): a
    title and the counts, then the list, one section per SECTIONS entry
    (`scope`: the one section or step shown, named in the title); each
    item is its mark, number, id and title on one line, its state
    wrapped under the title, then — while it is open — its commands; the
    NEXT item and one needing attention also say how and why
    (`show_all`, --all: every item). Then the summary: the counts per
    section as a table and one `! ` line per item needing attention or
    blocked (_summary_block), the legend, and the last line: the next
    item and what to do (`whole`: every item's result, for a scoped view
    with nothing left in it to name the next step elsewhere)."""
    from taxjson.lib.out import Doc, wrap
    its = {it.id: _project_cmds(it, root, year)
           for it in items(year, country)}
    num = {sid: i + 1 for i, sid in enumerate(its)}
    c = counts(results)
    d = Doc(_title(year, country, quick, scope, results), width_=width_)
    d.para(f"{c['attention']} need attention, {c['todo']} to do, "
           f"{c['blocked']} blocked, {c['manual']} to confirm, "
           f"{c['review']} to run and read yourself, {c['n/a']} n/a")
    for ln in run_info_lines(info, quick):
        d.para(ln)
    nxt = next_result(results)
    idw = max((len(r.id) for r in results), default=0)
    by_sec: Dict[str, List[Result]] = {}
    for r in results:
        by_sec.setdefault(its[r.id].section, []).append(r)
    for k, sec in enumerate(SECTIONS, 1):
        rows = by_sec.get(sec)
        if not rows:
            continue
        d.section(f"{k}. {sec.upper()}")
        for i, r in enumerate(rows):
            if i:
                d.blank()
            it = its[r.id]
            eff = r.effective
            mark = NEXT_MARK if nxt is not None and r.id == nxt.id \
                else SYMBOL[eff]
            head = f"  {mark} {num[r.id]:>2}. {r.id:<{idw}}  "
            lead = " " * len(head)
            for ln in wrap(it.title, d.w, head, lead):
                d.line(ln)
            if r.override:
                d.para(f"marked {mark_text(r.override)}"
                       + (f": {r.note}" if r.note else ""), lead)
                if r.finding:
                    d.para(f"the detector still says: {r.finding}", lead)
            elif r.detail and r.detail != NOT_CHECKED:
                # (an unchecked step: the list's own line says so once)
                d.para(r.detail, lead)
            # A done, forced or n/a item is its state line; an open one
            # adds its commands; the next one and one that needs
            # attention also say how and why (--all: every item).
            full = (show_all or (nxt is not None and r.id == nxt.id)
                    or eff == "attention")
            if full and it.how:
                d.para(it.how, lead)
            if full or eff in ("todo", "blocked", "manual", "review"):
                # (`its`: each item as it applies here, _project_cmds)
                for ln in _cmd_lines(it, d.w, lead, country):
                    d.line(ln)
            if full and it.why:
                d.para(f"Why: {it.why}", lead)
    _summary_block(d, results, its, num)
    d.blank()
    d.line("[x] done  [!] needs attention  [ ] to do  [b] blocked  "
           "[-] n/a  [f] done over a finding (--force)  [>] next")
    d.para("[m] confirm it, then `tjs checklist --done ID` (the step's id "
           "or number; several: `--done ID,ID`); [?] yours to run and read "
           "(`--done ID` ticks it off)")
    d.para("One at a time: `tjs checklist --walk`; one section: "
           "`--section N`; every item's commands and why: `tjs checklist "
           "--all`")
    d.para(_closing(results, nxt, its, num, root, quick, info, scope,
                    whole))
    return d.text()


def _closing(results: List[Result], nxt: Optional[Result],
             its: Dict[str, Item], num: Dict[str, int],
             root: Optional[Path], quick: bool,
             info: Optional[RunInfo], scope: str = "",
             whole: Optional[List[Result]] = None) -> str:
    """The last line: the next item and what to do; else why nothing is
    next (nothing checked yet, all passed, slow checks skipped, the year
    still open). A scoped view (`scope`: the section or steps shown)
    with nothing left says so for its scope, and names the next step
    elsewhere when `whole` (every item's result) has one; the [?] items
    are named only when the view has some (backlog TJ-0048)."""
    if nxt is not None:
        return (f"Next (step {num[nxt.id]}, {nxt.id}): "
                f"{_do(its[nxt.id], nxt, _inputs_label(root))}")
    if info is not None and info.never:
        return "Next: `tjs checklist --run` — the checks have not run yet."
    if all(r.passed for r in results):
        read = (": the [?] items are yours to run and read"
                if any(r.effective == "review" for r in results) else "")
        if not scope:
            return f"Nothing left to do now{read}."
        other = next_result(whole) if whole else None
        if other is None or other.id not in its:
            return f"Nothing left to do in {scope}{read}."
        return (f"Nothing left to do in {scope}{read}; next (step "
                f"{num[other.id]}, {other.id}): "
                f"{_do(its[other.id], other, _inputs_label(root))}")
    if quick or any(r.detail in (QUICK_SKIPPED, NOT_CHECKED)
                    for r in results):
        return ("Nothing to do now: `tjs checklist --run` (without "
                "--quick) checks the rest.")
    return "Nothing to do until the year ends: re-check then."


ACT_WIDTH = 100     # an `! ` line is never wrapped (docs/output-style.md)


def _act_line(head: str, detail: str, cmd: str,
              width_: int = ACT_WIDTH) -> str:
    """`! <head>: <detail> — <cmd>` within `width_` columns: a long
    detail is cut at a word and ends `...` (`--all` shows it whole)."""
    from taxjson.lib.out import act
    detail = " ".join(str(detail or "").split())
    # The command is said once, at the end: a detail closing on its own
    # `taxjson X` pointer loses it, and on "— run `taxjson X` (first)"
    # naming the line's command ("— run `tjs run` — tjs run").
    detail = re.sub(r"\s+—\s+`(?:taxjson|tjs) [^`]+`\.?$", "", detail)
    m = re.search(r"\s+—\s+(?:re-?)?run\s+(`(?:taxjson|tjs) [^`]+`)"
                  r"(?:\s+first)?\.?$", detail)
    if m and cmd and _detail_cmd(m.group(1)) == cmd:
        detail = detail[:m.start()]
    line = act(f"{head}: {detail}" if detail else head, cmd or None)
    if len(line) <= width_ or not detail:
        return line
    room = width_ - len(act(f"{head}: ...", cmd or None))
    cut = detail[:max(room, 0) + 1]
    cut = cut[:cut.rfind(" ")] if " " in cut else cut[:max(room, 0)]
    return act(f"{head}: {cut.rstrip(' ,;:—-')}...", cmd or None)


def render_summary(results: List[Result], year: int, country: str,
                   quick: bool = False,
                   width_: Optional[int] = None,
                   root: Optional[Path] = None,
                   info: Optional[RunInfo] = None, scope: str = "",
                   whole: Optional[List[Result]] = None) -> str:
    """The summary alone (after a `--walk`): the title with the done
    count, the counts table and the `! ` lines (_summary_block), the
    pointer to the list, and the last line: the next item and what to
    do (as render())."""
    from taxjson.lib.out import Doc
    its = {it.id: _project_cmds(it, root, year)
           for it in items(year, country)}
    num = {sid: i + 1 for i, sid in enumerate(its)}
    d = Doc(_title(year, country, quick, scope, results), width_=width_)
    _summary_block(d, results, its, num)
    d.blank()
    for ln in run_info_lines(info, quick):
        d.para(ln)
    d.line("More: tjs checklist (every step, then this summary); "
           "tjs checklist --all (each step's commands and why); "
           "tjs checklist --walk (one at a time)")
    nxt = next_result(results)
    d.para(_closing(results, nxt, its, num, root, quick, info, scope,
                    whole).replace("the [?] items", "the READ items"))
    return d.text()


def _summary_block(d: Any, results: List[Result], its: Dict[str, Item],
                   num: Dict[str, int]) -> None:
    """The summary, appended to `d` (the default view's second half,
    the whole of render_summary): a blank line, one table row per
    section shown with its counts (done, attention, blocked, to do, to
    confirm, to read), then one `! ` line per item needing attention or
    blocked (id, what, the command), items blocked for one reason
    sharing a line."""
    by_sec: Dict[str, List[Result]] = {}
    for r in results:
        by_sec.setdefault(its[r.id].section, []).append(r)
    body = []
    for k, sec in enumerate(SECTIONS, 1):
        rows = by_sec.get(sec)
        if not rows:
            continue
        sc = counts(rows)

        def n(*sts: str) -> str:
            v = sum(sc[s] for s in sts)
            return str(v) if v else "-"
        body.append([f"{k}. {sec}",
                     f"{sc['done'] + sc['forced']}/{len(rows) - sc['n/a']}",
                     n("attention"), n("blocked"), n("todo"), n("manual"),
                     n("review")])
    d.blank()
    d.table(["SECTION", "DONE", "ATTENTION", "BLOCKED", "TO DO",
             "CONFIRM", "READ"], body,
            aligns=["<", ">", ">", ">", ">", ">", ">"])
    acts = []
    # Items blocked for one reason (the configuration, no run yet) are
    # one line: the reason, and the items it holds up.
    blocked: Dict[str, List[Result]] = {}
    for r in results:
        if r.effective == "blocked":
            blocked.setdefault(" ".join((r.detail or "").split()),
                               []).append(r)
    for r in results:
        eff = r.effective
        if eff not in ("attention", "blocked"):
            continue
        it = its[r.id]
        # The command for THIS problem: the result's own, else the one
        # its detail names, else the item's first (2026-10 audit: a
        # missing local_timezone said "— tjs migrate").
        cmd = (r.cmd or _detail_cmd(r.detail)
               or (it.cmds[0].command if it.cmds else ""))
        cmd = "" if cmd == "-" else cmd
        group = blocked.get(" ".join((r.detail or "").split()), [])
        if eff == "blocked" and len(group) > 1:
            if group[0] is not r:
                continue
            ids = [f"{num[g.id]} {g.id}" for g in group]
            acts.append(_act_line(
                f"{len(group)} blocked ({', '.join(ids[:2])}"
                + (f" +{len(ids) - 2} more" if len(ids) > 2 else "") + ")",
                r.detail, "" if r.cmd == "-" else
                (r.cmd or _detail_cmd(r.detail))))
            continue
        acts.append(_act_line(f"{num[r.id]} {r.id}"
                              + (" (blocked)" if eff == "blocked" else ""),
                              r.detail or it.title, cmd))
    if acts:
        d.blank()
        for ln in acts:
            d.line(ln)


def render_guide(year: Optional[int] = None,
                 width_: Optional[int] = None,
                 section: Any = None) -> str:
    """Outside a project: every item as a numbered step with its
    commands, how and why — no marks (`section`: that section's, or
    those sections', steps alone)."""
    from taxjson.lib.out import Doc, wrap
    year = year or date.today().year - 1
    its = items(year, None)
    secs = _sections_arg(section)
    d = Doc("CHECKLIST — from install to filing, step by step"
            + (f" — {sections_label(secs)}" if secs else ""),
            width_=width_)
    d.para("Each step: the command(s) to type and why. "
           f"Worked examples: {GUIDE}.")
    for k, sec in enumerate(SECTIONS, 1):
        if secs and sec not in secs:
            continue
        d.section(f"{k}. {sec.upper()}")
        first = True
        for n, it in enumerate(its, 1):
            if it.section != sec:
                continue
            if not first:
                d.blank()
            first = False
            head = f"  {n:>2}. "
            lead = " " * len(head)
            for ln in wrap(it.title, d.w, head, lead):
                d.line(ln)
            if it.how:
                d.para(it.how, lead)
            for ln in _cmd_lines(it, d.w, lead, None):
                d.line(ln)
            if it.why:
                d.para(f"Why: {it.why}", lead)
    d.blank()
    d.para("In a project folder (or `tjs -C DIR checklist`) each step is "
           "checked and marked done or not, and the next one named.")
    return d.text()


# The run-clean verdicts that judged the books (d_run_clean): any other
# status (blocked, todo: no reports, a check that failed or was not made)
# judged nothing, and has no list of problems (backlog TJ-5890).
_JUDGED = ("attention", "done")


def _step_problems(r: Optional[Result]) -> Optional[List[Dict[str, Any]]]:
    """The run-clean step's `problems` in `tjs checklist --json`: each
    problem its detail joins, as every document gives one (lib/run_problems
    `as_doc`: `kind`, `text`; backlog TJ-5872: the detail alone was prose no
    script could split); [] when the step found none; None when it judged
    nothing (not checked, blocked, no reports yet: `_JUDGED`; it said [],
    "none found", while every view said the books are no full run's,
    TJ-5890), or its stored verdict kept none (`_stored_problems`)."""
    if r is None or r.problems is None or r.detail == NOT_CHECKED or r.status not in _JUDGED:
        return None
    return [as_doc(p) for p in r.problems]


def _item_json(n: int, it: Item, r: Optional[Result], is_next: bool,
               country: Optional[str]) -> Dict[str, Any]:
    command = (step_meta(it.id, country or "canada")[3] if it.check
               else (it.cmds[0].command if it.cmds else ""))
    return {
        "step": n, "id": it.id, "section": it.section, "title": it.title,
        "check": it.check, "command": command,
        "commands": [{"command": c.command, "note": c.note,
                      "country": c.country} for c in it.cmds],
        "how": it.how, "why": it.why,
        "status": r.status if r else None,
        "effective": r.effective if r else None,
        "detail": r.detail if r else "",
        **({"problems": _step_problems(r)} if it.id == "run-clean" else {}),
        "override": r.override if r else None,
        "note": r.note if r else "",
        "finding": r.finding if r else "",
        "next": is_next,
    }


def to_json(results: List[Result], year: int, country: str,
            info: Optional[RunInfo] = None,
            root: Optional[Path] = None) -> Dict[str, Any]:
    """The list as one document (SCHEMA_VERSION, docs/settings.md);
    `root`: the project, whose items are as they apply there, as the
    text view shows them (_project_cmds)."""
    its = {it.id: _project_cmds(it, root, year)
           for it in items(year, country)}
    num = {sid: i + 1 for i, sid in enumerate(its)}
    nxt = next_result(results)
    nit = its[nxt.id] if nxt is not None else None
    return {
        "schema_version": SCHEMA_VERSION,
        "in_project": True,
        "year": year, "country": country,
        "all_passed": all(r.passed for r in results),
        "counts": counts(results),
        "checked": info.checked if info is not None else None,
        "checked_oldest": info.oldest if info is not None else None,
        "stale": list(info.stale) if info is not None else [],
        "next": ({"step": num[nit.id], "id": nit.id, "title": nit.title,
                  "do": _do(nit, nxt)} if nit is not None else None),
        "steps": [_item_json(num[r.id], its[r.id], r,
                             nxt is not None and r.id == nxt.id, country)
                  for r in results],
    }


def _sections_arg(section: Any) -> List[str]:
    """A `section` argument: one SECTIONS entry, a list of them, or
    None, as the list of sections (empty: every section)."""
    if not section:
        return []
    return list(section) if isinstance(section, (list, tuple)) \
        else [section]


def guide_json(year: Optional[int] = None,
               section: Any = None) -> Dict[str, Any]:
    """Outside a project: the same schema, nothing evaluated
    (`section`: that section's, or those sections', steps alone)."""
    year = year or date.today().year - 1
    secs = _sections_arg(section)
    return {
        "schema_version": SCHEMA_VERSION, "in_project": False,
        "year": None, "country": None, "all_passed": None,
        "counts": None, "checked": None, "checked_oldest": None,
        "stale": [], "next": None,
        "steps": [_item_json(n, it, None, False, None)
                  for n, it in enumerate(items(year, None), 1)
                  if not secs or it.section in secs],
    }
