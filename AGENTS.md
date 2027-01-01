# taxjson: notes for AI assistants

taxjson computes capital gains, adjusted cost base (ACB), income and the
superficial-loss rule from broker CSV exports (Questrade, RBC Direct, IB,
Webull, Coinbase, Kraken, Wealthsimple's shipped layout, a generic mapping). Canada
first; the US engine (FIFO basis, wash sales) is experimental. It runs on the
user's own machine. Python 3.12+, `src/taxjson/`; the CLI is `tjs`.

## Helping someone use taxjson

1. **Start with `tjs checklist --run` in their project folder:** every
   step from install to filing, checked, the next one named (`tjs
   checklist` alone: the last run's verdicts). Then the detail behind a step: `tjs sanity` (positions against
   the broker's holdings), `tjs find-missing-history` and, in Canada,
   `tjs slip-audit` (T5 / T3 slips). The end of `tjs run` lists what to
   look at. Most problems are an input (a missing older export, a transfer
   in, an election not made), not a bug. Say which it is. A command's
   default output is the essentials; `--details` shows the rest.
2. **`docs/troubleshooting.md`: known problems.** Search both pages for the exact text, `grep -n 'text'
   docs/troubleshooting*.md`: an entry fixed by stable or older whose Fix starts with "upgrade" ("upgrade, then" a
   step too) is one line there (its title), whole in `docs/troubleshooting-history.md`; any other stays whole. Each
   entry says how to **check** it, the cause, the fix, the release that **fixed** it (newer than `tjs --version`:
   upgrade) and the code; what an upgrade asks (figures a re-run changes, breaking changes): `docs/upgrading.md`.
3. **Settings:** `docs/settings.md` (every taxjson.toml key). **Tax
   rules:** `docs/tax-rules.md`; the spec is `tjs tax-logic` (`--ids`).
   Commands: `docs/commands.md`; downloads: `docs/brokers.md`; out of
   scope: `docs/limits.md`; terms: `docs/glossary.md`; a first project:
   `docs/getting-started.md`; the year end: `docs/filing.md`.
4. **Where the code is:** `docs/architecture-map.md`. The commands are in
   `src/taxjson/cli/` and the run in `src/taxjson/pipeline/`: search them for
   the `cmd_<command>` or `stage_` name the map gives.

**Privacy.** Work from tjs command output. Never read the raw CSVs in a user's `inputs/`. Never put their amounts,
account numbers or names anywhere (issues, commits, docs, chat logs) without asking. `tjs redact` copies `inputs/` to a
redacted `inputs_redact/` (it keeps amounts): review it first.

**No tax advice.** taxjson is a calculator that shows its work. Explain what
it computed and which rule it applied; for what to file, point to the CRA or
IRS guidance and a tax professional.

**Reporting a bug** (`.github/ISSUE_TEMPLATE/bug_report.md`):
- Include: `tjs --version`, Python, the OS, the command, its `Error:` / `Warning:` lines, and the `tjs checklist` and
  `tjs sanity` summaries.
- Never include real amounts, account or slip numbers, names, the raw CSVs or anything copied from them.
- Reproduce it on a made-up CSV: copy the broker's `examples/*_demo.csv` (or `tjs init --demo DIR`), edit rows to the
  same shape (columns, actions, wording; made-up values and ids), confirm it fails the same way, and attach that file. A
  `tjs redact` copy is a fallback, attached only after the person has read all of it.
- Show the person the full report first; then file it with `gh issue create --repo taxjson/taxjson`, or give them the
  text.

## Changing the code

- **Set up:** `scripts/dev-setup.sh` (venv, editable install, ruff, mypy, the
  pre-push hook), then `source setup.sh`; the shell stage needs `sudo apt install shellcheck`.
- **Landing and releasing** (`docs/releasing.md`): `origin` is the private dev repo; only the publisher changes the
  public one, two to three hours after a release tag (hourly runs, `wait_hours` 1). Commit, then `house land` (PII
  gate, PR, merged on green CI; never `--no-verify`). Release: `scripts/release.sh vX.Y.Z --prepare`, then, once CI
  passed, `scripts/release.sh vX.Y.Z`; once published, `scripts/promote.sh`. Known bugs and tasks: `backlog.md` (TJ ids;
  dev repo only, not published).
- **Conventions the tests and hooks enforce:**
  - Canadian and US law never mix. Read the country only through `src/taxjson/lib/country.py`
    (the parse, characterize, engine: its leaf, `src/taxjson/rules/country.py`). `tjs tax-logic` is the spec: a tax change
    edits its `Rule` in `src/taxjson/lib/tax_logic.py` (id: `R.CA_SL_02`, `src/taxjson/rules/ids.py`),
    and the test cites it with `@rule(R.CA_...)` (`tests/tax_rules/`; `scripts/check_tax_rules.py`).
  - No personal data in the repo (pre-push: `scripts/check-pii.sh`). A money amount with thousands separators and cents
    added to a doc, CHANGELOG or comment stays under 1,000 or carries a `pii-ok` marker on its line.
  - No hard-coded security data (coin ids, tickers, ratios): it goes in the user's ticker.map or taxjson.toml, with an
    error naming the line to add.
  - Output follows `docs/output-style.md`: the command is always `tjs`; essentials first (a legend, the data, one-line
    `! ` items; the rest behind `--details`; `--json` unchanged); `Info:` / `Warning:` / `Error:` labels, `==>` steps; a
    message's later lines flush-left, one blank line after a message of more than one line (`out.show` / `out.emit`, not
    a loop of `print`); width 120 piped, the terminal's up to 160; captured `.diag` / `.sum` / work/ bytes stay stable
    (`TAXJSON_WIDTH=0`).
  - User files (taxjson.toml, ticker.map, .tt) go through `src/taxjson/lib/safe_write.py`.
  - Child Python: `lib/dispatch.py` `python_module_argv` (`-P`), never `[sys.executable, "-m", ...]` (imports a planted
    `json.py` from the cwd); in a project run `tjs`, never `python -m taxjson...`.
  - Synthetic test data only (ids like `U1234567` or `99900099`, made-up tickers). A test's
    temp file goes in a folder of its own (`tests/_tmpfiles.py` `private_tmpfile`), never the
    shared temp root: parsers read the broker CSVs beside a file. Folders: `tests/_paths.py`.
    Shared helpers: `tests/_support/` (a `SUPPORT_PREFIXES` prefix), never another test module (`CROSS_IMPORTS_MAX`).

## Gate

```sh
scripts/dev-setup.sh
scripts/ci.sh
python3 -I scripts/kit_checks.py
```

`scripts/dev-setup.sh` can run again at any time. `scripts/ci.sh`: lint, types, shell, consistency, tax-rules, PII,
architecture, suite in parallel, no-extras, fuzzers (`--quick` skips the fuzzers). Read its last line for PASS: a pipe
hides the exit status. `scripts/kit_checks.py` is CI's `kit-checks` job: a hit is fixed, or excepted in
`kit-checks.toml` with a reason and an expiry. One module:
`cd tests && TAXJSON_WIDTH=0 python -m unittest _hermetic test_x` (the runner's synthetic HOME first). Before pushing,
run the last two in a fresh `git clone` (it catches untracked files), the first of them as
`PYTHONPATH=$PWD/src PYTHON=<dev clone>/venv/bin/python3 scripts/ci.sh`. `house check` runs the block, then `house doctor`.

## The knowledge pack

`docs/troubleshooting.md` (the entries fixed by stable or older whose Fix starts with "upgrade", "upgrade, then"
a step too, are in `docs/troubleshooting-history.md`: `scripts/release.sh --prepare` moves them,
`scripts/troubleshooting_history.py`; any other stays whole), `docs/architecture-map.md`, `docs/tax-rules.md`,
`docs/settings.md` and the user pages above. Keep it true: a fix for a problem users can hit adds or updates its
troubleshooting entry (Fixed in: `unreleased`; the release script fills it in; one fixed again after it moved
goes back whole to the main file); one that moves a figure or asks something of users also goes in
`docs/upgrading.md`; moved code updates the map. A code reference: `` `path` — `sym1`, `sym2` `` (repo-relative
path; each symbol an identifier or literal fragment in that file). `tests/test_knowledge_pack.py` fails on a
missing file or symbol, an unknown `tjs` command, a "Fixed in" that is not a CHANGELOG release, or anything that
looks like personal data. `tests/test_settings_doc.py` fails when a taxjson.toml key, a project-file keyword or a
tax-logic rule is missing from settings.md or tax-rules.md.
