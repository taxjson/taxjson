# Releasing

taxjson has one development line, a sequence of release tags, and three
channels that name a release. Development happens in a private dev repo;
the public repo (`taxjson/taxjson`, what installers read) changes only
through the publisher, which publishes each release tag after a gate and a
wait ("How a release reaches the public repo", below).

| Line | What it is | Who runs it |
| --- | --- | --- |
| `main` | Development, on the dev repo. Changes land by pull request once CI passes (`house land`); every commit passes `scripts/ci.sh --quick`, the full gate before a release. The public repo's `main` holds one commit per published release, plus channel updates. | The maintainer; installs on the `dev` channel run the public `main`. |
| `vX.Y.Z` tags | Releases. Never moved, and never deleted but to cancel a release that has not published (`scripts/release.sh vX.Y.Z --cancel`); each one passed the full local gate (fuzzers included) and CI before it was tagged, and the publisher's gate twice before it was published. | Installs on a channel that names it, or pinned to it. |

| Channel | Points at | Moves when |
| --- | --- | --- |
| `latest` | the newest published `vX.Y.Z` tag | the publisher publishes a release you tagged (`scripts/release.sh`) |
| `beta` | the release `channels.json` on the public `main` names | you promote (`scripts/promote.sh vX.Y.Z beta`); the publisher copies it on its next run |
| `stable` | the release `channels.json` on the public `main` names — **what new installs get** | you promote (`scripts/promote.sh vX.Y.Z`); the publisher copies it on its next run |

There are no other channels: the installer's `dev` channel (the `main` branch) is gone, and a version is never remembered as a channel (`tjs upgrade vX.Y.Z` goes to one release, once).

## How a release reaches the public repo

The maintainer's clone has two remotes: `origin`, the private dev repo
(branches, pull requests, CI, release tags), and `public`, the public
repo, read only:

```bash
git remote add --no-tags public https://github.com/taxjson/taxjson.git
git remote set-url --push public DISABLED
```

(`--no-tags`: the public repo's tags are the publisher's own objects,
which would clash with the dev repo's.) Nobody pushes to the public repo:
its rulesets let only the publisher's deploy key update `main` and create
`v*` tags.

1. `scripts/release.sh` pushes an annotated `vX.Y.Z` tag to the dev repo.
2. The publisher (a private repository of the maintainer's that runs the
   publish kit on a schedule) picks the tag up and runs its gate on the
   tagged tree and its CHANGELOG section: the maintainer's private values
   (as keyed fingerprints), the generic personal-data patterns and
   gitleaks. A hit stops the release and opens a private issue naming the
   rule, path and line (never the value); the fix is a new patch version.
3. It posts a private digest of the public-facing text that changes, then
   waits `wait_hours` (1, in `publish.toml`) from that first gate. Meanwhile the maintainer can hold all publishing or
   reject this release; a moved or deleted dev tag cancels it
   (`scripts/release.sh vX.Y.Z --cancel` deletes it and records the
   cancel: "Cancelling a release that has not published", below).
4. On its first run once the wait is over it runs the gate again (private
   values added during the wait count too), then pushes one commit onto the
   public `main` (the tagged tree minus the files that never leave the dev
   repo, and with the public repo's own `channels.json`, below, as
   `Release vX.Y.Z`) and an annotated `vX.Y.Z` tag on it.
5. The public repo's `.github/workflows/release.yml` creates the GitHub
   release from that tag's CHANGELOG section (`scripts/release-notes.sh`),
   and `tests.yml` runs on the release commit. GitHub takes 125,000
   characters for a release's text: longer notes are cut after the last
   whole line within 120,000 bytes, and end with a line that names the
   CHANGELOG at the tag for the rest (`scripts/release-body.sh`; backlog
   TJ-6400: v5.0.0's notes had 294,396 characters, GitHub answered "body
   is too long", and the workflow made no release). The publisher's issue
   "a public workflow failed" is how such a failure shows: `kit status`
   names the failed step and the log's error line.

A channel move takes the fast lane: `scripts/promote.sh` lands the
`channels.json` change on the dev `main` and pushes a
`channels-YYYYMMDDTHHMMSSZ` tag (UTC) on that commit. On its next run the
publisher copies that one file onto the public `main` (`Update channels`),
after its gate (every release the file names must be published), with no
wait and no digest. Nothing else on the dev `main` rides along. A channel
moved backwards against the public `main`'s file must be stated in the
tag's message, one line `rollback <channel> <from> → <to>` per channel
(the gate refuses the copy otherwise, and refuses a line that states a
move the file does not make). The publisher takes the waiting
`channels-*` tags in name order, each against the public `main` as it
is then: a tag whose file is the public one changes nothing; any other
is gated, and a refused tag waits, tried again on every run, until a
newer tag publishes or changes nothing; a blocked one (a release the
public repo does not have, a tag that names no commit) is done for good
and moves nothing. `scripts/promote.sh` takes the waiting tags the same
way (`lane_take`), a waiting tag whose file names other keys than the
public file it will meet (every key read) refused, as the gate refuses it
(backlog TJ-5882), and writes a line for each channel moved back
(`stable`, `beta`, or both), the `from` being the release the public
file names when the publisher reaches the new tag. It names each waiting
tag the publisher refuses or blocks, and supersedes a refused one with a
newer tag.

A release publishes with the public repo's `channels.json`, not its own:
`channels.json` is a fast-lane path, and a release keeps the public copy of
each (publish kit B-019, kit-v15 and later: `Project.release_tree`,
`gate.lane_keeps`; the publisher's `kit_ref` is kit-v17
(722ac87d9bb6ddbe1cb1c4349f795528e937f92c), the revision the scripts model:
the owner's answer, recorded 2026-12-09 in `scripts/promote.sh`'s
`PUBLISHER_KIT_REF` line, backlog TJ-5887; a later `kit update` of the
publisher updates that record, and `KIT_REVISION` with it). So only the fast lane moves a channel: a release cut before a
promote no longer puts the channel back when it publishes (backlog TJ-5666;
on 2026-12-04 a release publish put beta back to v0.30.1, older than
stable), and no release waiting for the publisher holds a promote back, a
rollback included. The gate still reads the release's own copy: it refuses
a release whose `channels.json` is a copy the fast lane never knew (not the
public one, not one the public repo had before, and no fast-lane tag's on
the dev repo), which then waits for good, its tag stranded. The cut
refuses such a version commit before it tags ("The cut and the channels",
below). The rules `scripts/promote.sh` and `scripts/release.sh` copy from
the publisher name the kit revision they were read from (kit-v17,
722ac87d9bb6ddbe1cb1c4349f795528e937f92c), and each cites the kit function it
copies (backlog TJ-5729; the kit's rules as data, which the tests would run
the scripts on, are still to come).

So the public history never carries dev commit messages, branches or pull
requests, and a release is public two to three hours after it is tagged:
the publisher runs hourly, gates the tag on its first run after the push,
and publishes it on its first run once `wait_hours` (1) have passed since
that gate ended (kit-v17: `Project.advance`; the run an hour after the first
starts before that). GitHub may start a scheduled run hours
late; the maintainer can start a run by hand. Never published: `publish.toml`
(where and how the publisher publishes; its own copy must match),
`.github/dependabot.yml` (dependency updates run in the dev repo),
`backlog.md` (the list of known bugs and tasks, open ones included) and the
private-values provider `scripts/private-values`, which reads the
maintainer's private lists for the publisher's fingerprints. It prints
values: never run it where its output would be kept. The public repo's
`tests.yml` runs on a tree without any of the four (publish.toml's `exclude`
and its `values`): a test reaches such a file only through
`tests/_support/suite_unpublished.py`, which skips it there (backlog TJ-5869,
TJ-5881). On GitHub's runners (4 cores, their speed uneven: the whole
suite took one to more than two hours) each suite job is four, a quarter
of the suite each (`scripts/run_tests_parallel.py --shard K/N`, backlog
TJ-6408), with a limit of 120 minutes; the dev runner runs it whole, with
a limit of 60.

A pull request on the public repo cannot be merged there. The maintainer
brings it into the dev repo (the contributor stays the commit's author),
lands it, and closes the public pull request, which ships with the next
release.

## Channels — releasing often without moving new users

A tag is a release, and **tagging makes a release `latest` — nothing
more.** New installs take **`stable`**, which names a release in
`channels.json` on `main` and moves only when you say so:

```bash
scripts/release.sh v0.17.0 --prepare  # the version commit, landed on main (no tag yet)
scripts/release.sh v0.17.0            # once GitHub CI passed on it: tag, release — v0.17.0 is latest
scripts/promote.sh v0.17.0 beta       # beta   → v0.17.0
scripts/promote.sh v0.17.0            # stable → v0.17.0
scripts/channels.sh                   # where every channel points, and the releases
```

On the development machine the CLI has the same verbs. `promote` finds
the development checkout through `TAXJSON_DEV_DIR`, or the git checkout
the running `taxjson` is an editable install of:

```bash
tjs upgrade v0.17.0      # this machine's default → that release, now (the remembered channel is kept)
tjs upgrade latest       # ... or follow the newest tag from now on: then `tjs upgrade` after each release
tjs promote v0.17.0      # stable → v0.17.0   (tjs promote v0.17.0 beta; no version = what this machine runs)
tjs channels             # where everything points (works on any install; --json, all)
```

`tjs upgrade` builds the release as a copy beside the one in use and
makes it the default; every build checks that the copy is at the tag
and that its `tjs --version` reports that release, and stops (exit 1)
when either disagrees. `tjs deploy`, which did this for the one
checkout an older installer kept, is retired: it refuses and names
`tjs upgrade`. `promote` refuses anywhere no development checkout is
found; everyone upgrades with `tjs upgrade`.

So the rhythm is: tag as often as you like, and `tjs upgrade vX.Y.Z`
(or `tjs upgrade` on the `latest` channel) on your own machine once the
tag is published (the copy is a clone of the repository at that tag; it
runs your real books on the release before
anyone else moves to it); promote to `beta` when a release is worth testers'
time; promote to `stable` once it has run for a while without surprises
— real books run on it, `check-filed` clean. Rolling `stable` back is
the same command with an older tag (it asks first).
`scripts/check-consistency.sh` (every gate run, and CI's gates job, which
fetches the tags for it) checks that `channels.json` is one the installer
reads (a JSON escape, or a channel named twice once with no release, is
refused too: backlog TJ-5726), that `beta`
is not older than `stable` (in version order: v0.30.1 < v3.3.0 <
v4.0.10), and that every release it names is a tag.

### What promote does, and refuses

`scripts/promote.sh <tag> [stable|beta]` edits `channels.json`, commits
only that file as `Promote vX.Y.Z to stable` and lands it on `main`
through `house land` (the pre-push PII gate, then a pull request
merged once its checks pass; see "main takes pull requests only"). Then
it asks the publisher for it with a fast-lane tag (above).

**One pull request, minutes, and beta follows stable.** `beta` is never
older than `stable`. Promoting `stable` to a release newer than `beta`
moves `beta` to the same release in the same commit (`Promote vX.Y.Z to
stable and beta`), and the promote says so before it lands; with `beta`
already at that release or newer, it stays. So `scripts/promote.sh
v4.0.2` alone is one pull request that moves both. Promoting `beta`
never moves `stable`, and a `beta` older than `stable` is refused before
anything changes (roll `stable` back first). The pull request changes
`channels.json` alone, so CI's suite jobs run only the `channels.json`
tests ("A change to channels.json alone", below): its checks take a few
minutes, not the half hour of the full suite. `promote.sh` reads
`channels.json` as the installer does (`install.sh` `named`: an object of
`stable` / `beta` naming vX.Y.Z releases, nothing else, a repeated key's
last value; anything else is refused, to be fixed by hand) and writes it
whole. It never makes
a release tag and never rebuilds. Run again when the channel already
names the release, it makes the fast-lane tag unless the publisher, once
it has taken the tags still waiting, leaves the public repo saying so and
no refused tag waiting (after a pull request that merged once promote had
stopped waiting, for instance; an older forward tag still waiting gets a
newer one after it; a refused one, a tag that changes nothing). It
promotes only what GitHub holds, so it fetches first and refuses:

- off `main`, with uncommitted changes to `channels.json`, for `latest`
  (always the newest tag), or for a tag that is not a `vX.Y.Z` release;
- unless the local `main` is exactly `origin/main` (nothing unpushed
  rides along with the promote commit, and nothing newer is missed);
- unless the tag is an annotated tag that origin has (the same object as
  this clone's) and its commit is on `origin/main`;
- unless the release is published: the public repo has the tag (the
  remote `public`; without that remote it refuses too);
- before anything changes, when the new `channels.json` names a release
  the public repo does not have (the publisher would block the tag), or
  names a release for other channels than the public file does (the
  publisher's gate wants exactly the public file's channels, `publish.toml`
  naming none: a one-key file made from a `main` edited by hand would wait
  for good; `lane_guards`). Before anything lands it also refuses on
  evidence that the publisher runs a kit older than kit-v15: a public
  `Release vX.Y.Z` commit newer than v4.0.2 that changed `channels.json`
  against its parent (`kit_tripwire`, read before any gate waits, backlog
  TJ-5884; the read, `kit_evidence`, and `TRIPWIRE_AFTER` are in
  `scripts/release-versions.sh`; update the publisher's `kit_ref`),
  but for a rollback, a promote that moves no channel forward on the public
  repo: that goes on, with a WARNING that a later publish could undo it. A
  fast-lane tag on origin named after now (a clock behind, a name typed
  wrong) is no refusal: the new tag is named after it (its 14 digits plus
  one) and the promote says so, since the publisher takes the tags in
  name order and a tag on origin is never deleted (backlog TJ-5730). Only
  a late tag that no name comes after (its 14 digits all nines) refuses,
  before anything changes;
- a release waiting for the publisher, or one prepared and not cut,
  holds nothing back: its publish keeps the public `channels.json` (kit-v15
  and later), so it never undoes the promote (backlog TJ-5666), and a
  rollback goes through at once while a fix waits (backlog TJ-5863).

The channel's current release is read from `origin/main:channels.json`
(the public `main` gets that file through the fast lane). Moving a channel **forward** also needs CI: the
GitHub Actions `tests.yml` run for the push of the tag's commit to
`main` must have passed (`scripts/github-ci.sh`, the same check the
release cut makes; a run still going is waited for, up to
`TAXJSON_CI_WAIT_MINS` (60); no run, a failed run, one still going at
that limit, or no `gh` refuses).
`TAXJSON_PROMOTE_IGNORE_CI=1` promotes without that check and prints a
warning. A forward move then needs **the live install of the release**
(backlog TJ-5831; the owner's ruling of 2026-12-08: required): the public
repo's `live-install.yml` run for the publisher's push of the tag `vX.Y.Z`,
on the commit the public tag names, must have passed on both its jobs, the
hosted Linux one and the hosted macOS one (`promote.sh` `live_gate` asks
`scripts/github-ci.sh` with `--workflow live-install.yml`, `--event push`,
`--ref vX.Y.Z` and `--jobs 'ubuntu- macos-'`). That run installs with the
release's own `install.sh`, from the public repo (backlog TJ-5860): it is
the only run of the release's installer on macOS. Every verdict names the
installer the run checked (`live_installer`, from the tag's own workflow: a
release tagged before 2026-12-09 ran the site's line there, the installer of
the release stable names), a pass on a line of its own ("✓ The live install
of vX.Y.Z passed on Linux and macOS with vX.Y.Z's own installer"); and only a
run of the release's own installer counts (backlog TJ-5883): a release whose
run is the site's line, or whose tree has no `live-install.yml`, is refused
before anything is asked of GitHub, whatever its run says (`live_own`), so
v4.0.1 and v4.0.2 go no further and the next release does.
**The site's line** (the documented line through
the website's wrapper, which runs the installer of the release stable
names) runs on the same push in a workflow of its own,
`live-install-site.yml`, which no gate reads: a defect in stable's
installer would otherwise hold every release until stable moved, and
stable moves only through this gate. `promote.sh` says its verdict on a
line of its own for each release it gates, before the gate's own
(`site_line`): "✓ The site's line … passed", or a WARNING that it did NOT
pass (why), could not be read (no `gh`, GitHub not answering, or the
workflow unknown to GitHub until the first release that carries it is
public), is still running (not waited for: its page named; read again
once the gate's own wait is over, when the gate waits), or has no run
(a release tagged before the workflow). A failed site's line is mended by moving stable to a release
whose installer is sound, or by the website. A run still
going is waited for (up to `TAXJSON_CI_WAIT_MINS`, 135 minutes here unless
set: the job's own limit is 125); a failed or cancelled run, one with a job
skipped or missing, no run yet ("No live-install run for vX.Y.Z yet: the
publisher's push of the tag starts it"), no `gh`, or GitHub not answering
refuses the promote, nothing changed. No switch skips it:
`TAXJSON_PROMOTE_IGNORE_CI` skips the `tests.yml` check alone. So the order
after a cut is: the publisher publishes the tag, its push starts the live
install on the public repo, and once that has passed on both machines,
`scripts/promote.sh vX.Y.Z beta` (or stable). A release whose live install
failed is not promoted: fix the installer on `main` and release the next
patch. Only the run for the tag's push counts. A re-run of it does
(`gh run rerun <id> --repo taxjson/taxjson --failed`, for a download that
failed: its latest attempt is read); a run started by hand
(`workflow_dispatch`) does not, since GitHub's answer cannot tell one
started on the tag from one started on a branch of the same name, which
checks the latest channel instead of the release. A release whose tag push
started no run at all (Actions down then) is not promoted: release the next
patch. The job name prefixes (`LIVE_JOBS`) and the workflow's file name are
`promote.sh`'s as checked out, not the tag's: rename either, and a release
tagged before the rename is refused until `promote.sh` reads both names
(the suite holds `LIVE_JOBS` to the workflow on `main`). The same checks
hold the fast-lane tag (`lane_gates`), which is what moves the public
channels: for each release the tag moves a public channel forward to, once
the publisher has taken the tags waiting, they are asked before the
promote's commit (so `main` never moves without its tag) and again before
the tag, unless this run asked them already. That covers `main` naming a
release no promote checked (a promote landed before these checks existed,
or a hand edit landed by `house land`): run then, `promote.sh` makes no
commit, only the tag. Passed over: beta moving to the release the public
repo names for stable (a beta that catches up with stable, or is put back
to it: stable's users run it already), and a move back. Stable moving to
beta's release is held as any forward move: it is the move that reaches
stable's users, so a release tagged before `live-install.yml` existed
(v4.0.0) cannot be restored to stable through the fast lane either. When another channel's move rides on the tag from `main`'s file (a
rollback of stable with an unchecked beta on `main`), the refusal names the
way out: move that channel back on `main` first (`scripts/promote.sh
<the public release> beta`), then promote again. A forward move then runs
`scripts/check-public.sh`: it reads
what the public repo serves beside the code — every release's notes,
every issue and pull request, their comments and each pull request's
reviews (`gh api`, read-only) —
and scans it
with `scripts/check-pii.sh` (release notes as `--message`), naming the
item of each hit, masked; a hit stops the promote. Without a working
`gh` that scan is skipped with a warning. Run it any time:
`scripts/check-public.sh` (exit 1 a hit, 2 cannot check). Moving a channel BACKWARDS (a rollback) is not held to CI
nor to the live install, since an older tag may predate a fix, and asks `[y/N]` first;
anything but `y` changes nothing. When the promote cannot land (main
moved on meanwhile, the PII gate refuses, a check fails), the promote
commit is taken back off the local `main`: only that commit (the script checks HEAD is it,
its parent the `main` it started from, its only file `channels.json`),
and other staged or uncommitted work is left alone. When `house land` is
still waiting at its timeout (exit 3), the pull request stays open; run
`scripts/promote.sh` again once it merges. Trailers
go on the commit only when you pass them:
`TAXJSON_PROMOTE_TRAILERS='Co-Authored-By: …' scripts/promote.sh v0.17.0`.
`TAXJSON_SLUG` names the dev repository when `origin` is not a
github.com URL (`release.sh` reads it too);
`TAXJSON_PUBLIC_SLUG` the public one (default: the remote `public`'s
address, else `taxjson/taxjson`), which `check-public.sh` scans.

### What the installer does with a channel

`install.sh` (what `tjs upgrade` runs) resolves `stable` (the default),
`beta` or `latest` (`--channel NAME`, or `TAXJSON_CHANNEL=NAME`;
`release`, the old name, means `latest`), prints `channel stable →
release v0.17.0`, builds that release as a copy in the versions folder
when it is not installed, makes it the default, and
remembers the channel in `~/.config/taxjson/channel`,
so `tjs upgrade` follows the same channel. Only a channel is
remembered: a version named (`--version vX.Y.Z`, `tjs upgrade vX.Y.Z`)
moves the default there once. A channel never moves the default
backwards — a machine running ahead of its channel (after `tjs upgrade
vX.Y.Z`, or a switch from `latest` to `stable`) stays put until the
channel passes it; naming a
version is how to go back. It installs only an annotated tag on
`main`'s history (tags are not signed; this is not a signature check).
`TAXJSON_DRY_RUN=1` (`tjs upgrade --dry-run`) prints what it would pick
and do, and stops: the releases are read into a temporary folder that
is removed, and nothing on the machine is made or changed.

The installer script is on the `stable` schedule too: taxjson.com's
`install.sh` shim fetches it from the release `stable` names, not from
`main`. A change to `install.sh`
reaches new users when you promote the release that carries it. The
first release that carries channels needs promoting to `stable` before
`--channel` works through the shim: until then the shim runs the older
installer, which installs the newest release and knows no `--channel`.

### What the installer keeps

`install.sh` always runs as a file. The install line, `bash -c "$(curl
-fsSL https://taxjson.com/install.sh)"`, runs the website's wrapper,
which writes the release's installer to a private temporary folder and
runs it there (`bash "$TMP/install.sh" "$@"`); `tjs upgrade` runs it
from a private temporary copy too. So its size has no limit. (Until the
website's release v2026.12.2 the wrapper handed the whole script to
`bash -c` as one argument, which Linux allows 131,072 bytes, and the
script was held under 110,000.) It is written for bash 3.2, the bash
of macOS: nothing bash 4 added, `$BASHPID` only with a fallback, and a
case pattern inside a `$(...)` written `(pattern)`
(`tests/features/install/test_installer_runs_on_bash_3_2.py`). It
holds only what must run before any taxjson exists: reading the
releases into the mirror, building a copy, the shims and launchers, the
default, the locks. What can run in an installed taxjson is Python: the
look at an older install and its removal
(`src/taxjson/lib/older_install.py`), `tjs channels`, the version
commands. The layout is described in
[commands.md](commands.md#tjs-install) and
[upgrading.md](upgrading.md#switching-versions).

The releases are read by full ref names (`refs/heads/main` in the
mirror, `refs/remotes/origin/main` in a copy): a tag named `main` or
`origin/main` on the remote is never taken for the branch.

## Dependency locks

The installer installs dependencies only from `requirements/*.txt`
(hash-pinned; SECURITY.md, "Release integrity"). `scripts/lock_deps.py`
writes them with uv (`pipx install uv`): one resolution of every lock,
universal over platforms and Python 3.12+, nothing published in the last
7 days (`--cooldown-days`), then a wheel-coverage check for Linux
x86_64 / aarch64 and macOS arm64 / x86_64 on Python 3.12–3.13 (it fails
when `build`, `core` or `fx` lack one; other extras are reported, and
install.sh installs the core package where an extra has no wheel). A
known gap in an optional lock is listed as accepted instead
(`ACCEPTED_GAPS` in the script, with the reason): today Intel macOS has
no cryptography 50 wheel, which `all` and `generate-parser` pin for
google-auth. `--coverage` says when an accepted gap is no longer seen;
remove it then.
Regenerate and commit them:

- whenever `pyproject.toml`'s dependencies or extras (or taxjson-fetch's
  dependencies) change: `tests/test_dependency_locks.py` fails until
  you do;
- before each release, so new installs get current fixes;
- on a Dependabot security alert for a pinned package (the alert names
  the file in `requirements/`). When the fixed version is newer than the
  cooldown, let that one package past it:
  `scripts/lock_deps.py --security-update PKG` (repeatable; the locks'
  header names it under `security-updates`); every other package keeps
  the cooldown. `pip-audit --disable-pip --no-deps -r requirements/<lock>.txt`
  shows what is still flagged. Dependabot's pip updates skip
  `requirements/` (`exclude-paths` in `.github/dependabot.yml`); a pull
  request that edits a lock anyway is closed and replaced by a
  regeneration — the test refuses a hand-edited lock (`body-sha256`).

Review the diff (new packages especially) before committing.

The dev lock (`requirements/dev.txt`) also pins the linter and the type
checker: `tests.yml`'s lint job and `scripts/dev-setup.sh` both install ruff
and mypy from it, so the local gate lints and type-checks as CI does, and a regenerated lock moves both (re-run
`scripts/dev-setup.sh`; `scripts/ci.sh` notes a venv whose ruff differs).
A new ruff can also move the counts `scripts/check_architecture.py` records,
and the gate then fails with no code changed. It names the version
difference. After `scripts/dev-setup.sh`, record the new counts in the same
commit as the lock: `scripts/check_architecture.py --accept-growth=ruff`.
A new mypy can likewise fail the types stage with no code changed (a new
strict check, or a release that no longer reads `python_version = "3.12"`):
the gate notes a venv whose mypy differs from the lock's; fix the errors it
names in the lock's commit.
shellcheck, which the gate's shell stage and the lint job run
(`scripts/check-shell.sh`), is in no lock: it is Ubuntu's `shellcheck`
package, 0.9.0 on Ubuntu 24.04, on GitHub's ubuntu-24.04 runners and on the
dev repo's own runner, and the script notes another version (which can
report other hits: fix them, or except each at its line with its reason).

## Dependency and code checks (the publish kit's)

Every pull request of the dev repo also runs the publish kit's checks
(`kit-checks` job, `.github/workflows/kit-checks.yml`; publish-kit SPEC.md
section 14), and `kit preflight` runs them again on what a tag carries:

- **known-vulnerable pins**: `osv-scanner` asks OSV.dev about every pinned
  version in the lock files `kit-checks.toml` lists (every
  `requirements/*.txt`; a new lock goes into that list too);
- **unsafe code patterns**: `opengrep` with the kit's selection of the
  opengrep-rules security rules over the tree.

Every hit blocks, whatever its severity, unless `kit-checks.toml` excepts
it: one advisory id in one lock file, or one rule id in one path, each with
a reason and an expiry date (an expired exception fails like a hit; `kit
doctor` lists those expiring within 14 days). The file is published, so
the reason holds no private values. Today's exceptions are two SHA-1
fingerprints that are stored and compared, not security uses: the row stems
that number parsed rows and the hash a ticker.map marker carries of its
line (`tests/test_kit_checks.py` keeps them the only SHA-1 uses in `src/`).
soupsieve 2.10's three selector advisories, excepted until Python 3.12
became the floor (TJ-3327), went with the locks' branch for Python before
3.11.5.
Inline `nosemgrep` comments and `.semgrepignore` files are not honoured.

`scripts/kit_checks.py` is an unchanged copy of the kit's
`checks/kit_checks.py` (`kit doctor` compares the two; a kit release with a
new tool version or rules commit means copying it again). Run it locally
on a clean checkout, not the working tree: the tools scan every file
there, `venv/` and stray worktrees included:

```bash
python3 -I scripts/kit_checks.py              # 3.11+; fetches the pinned tools into ~/.cache/publish-kit/checks once
python3 -I scripts/kit_checks.py --only deps  # or --only code
```

A dependency hit is fixed by regenerating the locks with the fixed version
let past the cooldown (`scripts/lock_deps.py --security-update PKG`,
above). `house land` waits for the job like every other pull-request
check, and counts a workflow every pull request triggers (no `paths`
filter) whose run GitHub has not created yet as pending.

`scripts/release.sh --prepare` does not run `kit_checks.py` itself, on
purpose: it lands the version commit through `house land`, so the
`kit-checks` job runs on that commit's pull request, on the very tree the
cut tags (`house land` merges only onto the base the checks ran on), and a
hit closes the pull request before anything is tagged. A local run would
repeat the same script on the same tree, and would need an export of it
(the tools scan every file of a working tree), Python 3.11+ and the
network. What the job cannot see is an advisory published after it ran;
`kit preflight taxjson` runs the publisher's gate and the kit checks on
the version commit again before you cut, if you want that answer first
(the publish kit's command: yours to run, since it runs the private-values
provider); Dependabot alerts cover the time after.

## Cutting a release

Two steps, so the commit that is tagged is one GitHub CI has passed:

```bash
scripts/release.sh v0.17.0 --prepare   # or 0.17.0 — both forms are accepted
# … GitHub CI runs on the version commit's push to main …
scripts/release.sh v0.17.0             # the cut
```

**`--prepare` makes the version commit and lands it, without a tag.** It
refuses on a dirty tree, off `main`, behind `origin/main`, when the tag
exists (here or on origin), or when the version was cancelled
(`## vX.Y.Z (cancelled)` in CHANGELOG.md: it names the next free version),
and when a feature new in the `FEATURES` of
`src/taxjson/lib/requires.py` since the last tag (a name the tag's list
did not have; a released feature's edited line is not checked) names a
version other than the one being prepared (a layout change's line names
the release that first reads it: `requires_taxjson` asks for it, and a
development tree, which reports the last release, runs it by
`newest_read`; set the line's version, commit, prepare again). It promotes the CHANGELOG's `## Unreleased`
section to `## v0.17.0 (date)`, each `Fixed in: unreleased` in
`docs/troubleshooting.md` to the tag and `docs/upgrading.md`'s
`### Unreleased` (when a change asked something of users) to
`### v0.17.0`, moves the troubleshooting entries of the bugs an upgrade
to the stable release fixes (below), bumps `pyproject.toml` — and, in
lockstep, `packages/taxjson-fetch/pyproject.toml` (the broker-fetch
plugin's version and its `taxjson>=` floor) — scans the release notes,
runs the **full** local gate (or reuses a recorded PASS of the same tree:
"Reusing a PASS" below), commits `release v0.17.0` and publishes `main`
through `house land` (the pre-push PII gate, then a pull request
rebase-merged once its checks pass). That push is the one in
`publish_main`, the only place `release.sh` publishes `main`. GitHub CI
then runs `tests.yml` on the version commit's push to `main`. That run
exists only when the version commit is the head of its push, so it must
land last: should a check fail on its pull request, a flaky one is landed
again as it is (`house land`), but for one that needs a fix the
version commit is taken back first (`git reset --keep HEAD~1`), the fix
landed, and `--prepare` run again. `--prepare` refuses an earlier version
commit, not yet landed, that has commits on top of it. It refuses too,
changing nothing, when the version commit has landed and local `main` has
commits on top of it that have not (backlog TJ-5833): going on, it would
fold their notes into the version and name it in their `Fixed in` lines,
while the cut still tags the landed version commit, which holds none of
them. Land them first; their notes stay the next release's (or, when the
cut refused because a channel moved, `--prepare` run again on top of
`main` makes the version commit anew, and they are in the release).

**`--prepare` also prunes the troubleshooting page** (backlog TJ-5631).
Each entry of `docs/troubleshooting.md` whose **Fix** starts with
"upgrade" ("upgrade, then" a step of the user's included) and whose
newest Fixed in is the stable release `channels.json` names at that
moment, or an older one, moves unchanged into `docs/troubleshooting-history.md` under its
section's heading and leaves one line at the end of its section, under
"Fixed in older releases": its title, the release and the page it is in.
That line holds the title alone, so a message search reads both pages
(`grep -n 'text' docs/troubleshooting*.md`). The links to a heading that
moved (in the files git tracks in `src/`, `docs/` and the root pages)
follow it; the two pages hold no link to a heading of either (the test
refuses one: a later cut could move it).
`scripts/troubleshooting_history.py` does it, in the version commit:
`--prepare` lists the files it would change before anything changes (a
page it refuses, or a checkout with the history page and no mover, stops
the prepare with nothing changed), runs it before the `Fixed in` lines
name the new release, and checks that a second run would change nothing
(`--check`). The history page records the stable release it was cut at,
`<!-- cut at: vX.Y.Z -->` near its top. `tests/test_knowledge_pack.py`
reads that line, not `channels.json`, so a promote, which commits
`channels.json` alone, never fails the suite: what the new stable
release fixes moves at the next prepare, whose version commit runs the
full suite anyway. The cut never moves back: after a rollback the mover
says so and moves nothing. By hand,
`python3 -I scripts/troubleshooting_history.py --check` says whether a
prepare would move anything now. An entry fixed again after it moved
goes back whole to `docs/troubleshooting.md` (Fixed in: `unreleased`,
which `--prepare` fills in on that page only), its line removed; one
whose Fixed in in the history page names a release newer than the cut
stays there, and the mover says so. An entry whose **Fix** does not
start with "upgrade" stays whole in `docs/troubleshooting.md`, whatever
its release: one in the history page is refused, by the mover and the
test, and goes back whole with its line removed. A cancel leaves the move as
it is.

**The cut tags that commit once CI has passed on it.** It refuses unless
the local `main` is exactly `origin/main`; the version commit is on `main`
(the newest commit whose change made `pyproject.toml` say the version,
found by content — a rebase merge gives the landed commit a new id — with
the CHANGELOG's `## v0.17.0 (date)` heading and the plugin's version); the
tag is free here, on origin and on the public repo (a tag name the public
repo has is used for good); and the GitHub Actions `tests.yml` run for
the push of **that exact commit** to `main` succeeded
(`scripts/github-ci.sh`: it waits up to three minutes for the run to be
listed, waits for a run still going — up to an hour,
`TAXJSON_CI_WAIT_MINS`, then stops with the run's address: a run queued
while the self-hosted runner is offline would wait as long as it is
off — and names a failed one; there is no override). A pull request's run does not count: it tested a merge onto
whatever its base was then. (The push run itself may rest on it: when the
pushed tree is exactly the tree the pull request's run tested, its suite
jobs say so and run nothing again — "The push of a landing", below — and
the run still concludes with success or failure on the version commit.)
It also refuses a version commit whose
`channels.json` the publisher's gate would refuse ("The cut and the
channels", below), and a cancelled version. Then it makes the annotated tag on the version
commit (not on later commits, which it names), runs the pre-push gate on
it, runs the installer of that commit for real (below), and pushes that
one tag by name to the dev repo — never
`git push --tags` (a checkout can hold tags that must not be public; the
pre-push hook refuses any other tag). A failed installer check, or a
refused tag push, deletes the local tag again. The cut needs `gh`, logged
in: without it nothing is tagged.
The publisher does the rest ("How a release reaches the public repo"),
and the public repo's `release.yml` creates the GitHub release
(`gh release create vX.Y.Z --verify-tag -t "taxjson vX.Y.Z"`) from the
CHANGELOG's `## vX.Y.Z` section at the tag.

**The cut runs the installer for real before the tag is pushed**
(`live_check` in `scripts/release.sh`; TJ-5633). Once the
publisher has published a tag the release is immutable, and the public
repo's live install (below, "Checks on GitHub besides the suite") runs
only then: an installer broken there costs the next patch version, and
every install made from it meanwhile. So the cut, with the tag made but
only in this clone, runs the version commit's own
`scripts/live_install_check.sh --installer <file> --repo <bare clone>
--release vX.Y.Z`: the check is the copy the tag carries, the one the
public repo's `live-install.yml` runs on its push (backlog TJ-5880: the cut
and the gate judge with one text), and the installer is the version
commit's own `install.sh`, each written to a file (not the working tree's
copies, which may be later: a difference in the check or in
`live-install.yml` is said), and the repository is a bare clone of this checkout
in a temporary folder, which holds the new tag and the older releases the
check installs beside it and converts from (`v3.3.0`); origin and the
public repo are not read. The check runs, with the real git and pip:

- the documented line, the version commands and a demo project's `tjs run`;
- the shim text against its number;
- the upgrades existing users take. The newest earlier release that has
  the version commands is installed by its own installer, and its
  `tjs upgrade vX.Y.Z` follows: that older installer builds this release
  (backlog TJ-5635). Then a demo project runs on this release and on the
  earlier copy. The same again, in a home of its own, from the release
  the public repo's `channels.json` names for stable (`--stable-from`: what
  users on stable have, since the publish keeps that file) when that is
  another, older one with the version commands (backlog TJ-5838): most
  users take that upgrade once the release is promoted, and it is
  stable's installer that builds it then. Only the named form `tjs upgrade
  vX.Y.Z` is run;
- this release's installer with no option. It installs the release stable
  names, today an older one. The site's wrapper instead runs the installer
  of the release stable names (TJ-5610), so only the public repository's
  `live-install-site.yml` run, which goes through the wrapper, is the
  site's line itself;
- `--version v3.3.0`, a release without the version commands, which builds
  one that has them beside it. While stable is such a release, the line
  with no option already does this, and the step says so;
- the conversion.

Its steps are listed under "Live install" below. The bare clone holds main
with its `channels.json` (the line with no option reads it) and every
earlier release. The homes share one pip cache in the check's folder, and
pip still checks every hash. A previous release whose own installer cannot
build later releases is excepted in `FROM_EXCEPTIONS` (playbook: "a defect
in vA.B.C's own installer"), a line that goes in before the version commit:
the cut refuses a release this checkout excepts and the version commit does
not, naming the next patch version, since neither its check nor the public
repo's run would read the line (a reason reworded since is said, not
refused). It needs the network (pip) and about eleven pip builds (the release, the other release, each upgrade's earlier release and the release it builds, stable, the helper and the conversion), tens of minutes on a slow machine; the cut says
so before it starts. Its installs run in an empty home of its own, so
your install is never read or written, and the cut passes it none of
your `TAXJSON_*` settings but `TAXJSON_PYTHON` (the interpreter the
installer builds with), nor `LIVE_EXTRA_PATH` (tools the check would put
in front of its `PATH`: a stand-in `pip` there would pass any installer). On a failure the cut deletes the local tag and stops,
quoting the check's `FAIL (<step>): …` line; nothing is pushed. The
check's output and its scratch folder (the homes it installed into) are
kept in the cut's temporary folder, which the message names; the bare
clone is removed. There is no switch to skip it: a check that cannot
run — the network or PyPI down — stops the release as a failed one does;
once it is back, run the cut again. A broken installer is fixed on `main`
and released as the next patch version (the version commit already on
`main` is never tagged). Stopped by Ctrl-C while it runs, the cut deletes
the local tag too, and the whole temporary folder: the check's scratch
folder is inside it. This run is on the maintainer's machine (Linux);
macOS, and the line through taxjson.com, run only on the public repo,
after publication.

The notes are published apart from the code (as the GitHub release), so
they are scanned with `scripts/check-pii.sh --message` (the
commit-message scan: denylist, figure list, generic patterns, money
amounts) by `--prepare` before anything is committed and by the cut
before it tags; the publisher's gate scans them twice more and
`release.yml` once more (generic patterns) before the release exists. A
hit stops the release. (A published release's notes can still be edited,
even on an immutable release — see "Something private leaked into a
release" — but a scan before they are published is the point.) They are
always the CHANGELOG section: the old `--notes FILE` is refused, since the
public release could not carry it.

**The cut and the channels.** Neither step edits `channels.json`, and the
publish keeps the public repo's copy, whatever the version commit's says
(above), so a promote that lands before or during the cut holds nothing
back. `--prepare` refuses, with nothing changed and no version used, when
`main`'s `channels.json` (the one its version commit would carry) is one the
publisher's gate would refuse, and the cut refuses the same of the version
commit's, nothing tagged or pushed, exactly as the gate reads it
(`channels_known`, kit-v17: `gate.lane_keeps`, `gate.kept_entries`,
`gate.lane_history`, `gate.lane_check`, `gate.copy_of`, `Project.lane_revs`):
a folder in the file's place, or
a copy, compared by its mode and object id, that is not the public repo's
now, not one the public repo had before, and no `channels-*` tag's on origin
("no file" counts: once the public repo had the file and it went, or a
fast-lane tag's commit without one); nothing is checked while the public
repo has never had the file (a release brings its first copy). Such a copy comes from a hand
edit landed with no fast-lane tag, or a promote whose fast-lane tag was
refused, prepared before its tag was made; tagged, the release would wait
for good. The refusal names the way out: while `main` still has that file,
its fast-lane tag (`scripts/promote.sh <the release main names for
stable>` lands nothing and tags `main`; the refusal names the channels it
moves), then the prepare or the cut again; a copy that differs from the
public one in its mode alone gets no fast-lane tag (promote.sh sees the
same object): put the mode back (`git update-index --chmod=…`), then, at the
cut, a cancel; at the cut, a copy `main` no longer has: a cancel of the
prepared version and the next one prepared on top of `main`.
Before it waits for GitHub CI or tags, the cut reads the tripwire's
evidence as `scripts/promote.sh` does (`kit_evidence`: a public `Release
vX.Y.Z` commit newer than `TRIPWIRE_AFTER` that changed `channels.json`, so
the publisher ran a kit older than kit-v15) and refuses on it, naming the
kit's update (backlog TJ-5884). Once the tag is pushed the cut says what the public file holds (the
publish keeps it: "stable stays …" is read from the public repo, backlog
TJ-5837, TJ-5862) and each channel `main` names another release for, which
a fast-lane tag moves. A second `--prepare` once the version commit has
landed says the release is already prepared and changes nothing; a
`## vX.Y.Z (date)` heading written by hand takes the notes under
`## Unreleased` when the version is prepared (CHANGELOG.md's sections merged
by name, a line in a fenced code block never a heading, a `## vN
(cancelled)` section between the two left where it is; every `### Unreleased`
of docs/upgrading.md into `### vX.Y.Z`).

The gate runs
the test suite only: a handful of tests drive the real pipeline, but on
synthetic two-trade projects written into temporary directories and
deleted afterwards. Nothing in the suite or the release script reads a
real tax project. The gate also runs `scripts/check-pii.sh` (personal data
and secrets, plus the maintainer's private denylist and the maintainer's
private figure list), the same scan the `pre-push` hook applies to every
push. Refresh the figure list after each year's run, before releasing —
`scripts/check-pii.sh --collect-amounts <project dir>...` (salted hashes
of the figures in each project's `reports/`, `work/*.sum`, `*.toml` and
`*.tt`, and of the distinctive amounts, prices, quantities, reference
codes and clock times in its raw `inputs/` exports, merged into
`~/.config/taxjson/pii-amounts`; see CONTRIBUTING.md) — so no figure from
your own books can reach the tree, a pushed commit or a commit or tag
message.

**The gate is both:** the full local `scripts/ci.sh` (fuzzers, the private
lists) before the version commit is made, and GitHub CI (the Python
3.12 and 3.13 matrix, the extras, gitleaks, the per-commit PII scan) on the
version commit before it is tagged, the installer run for real on it
before the tag is pushed, then the publisher's gate twice before
it is published. A CI failure on the version commit means nothing is
tagged: re-run a flaky run on GitHub and cut again, or
fix `main` and prepare the next patch version.

### Cancelling a release that has not published

`scripts/release.sh vX.Y.Z --cancel` stops a release that must not
publish: one tagged and waiting for the publisher, or only prepared. The
publisher drops a release whose dev tag is gone, so deleting the tag is
the cancel (kit-v17: `Project.releases`); the script also records it, so
that nothing later takes the version for a release still to come. The order, the
owner's: check the record here, delete the tag, then land the record
(backlog TJ-5830).

1. It checks everything before it changes anything: the local `main` is
   not behind `origin/main` and has no commit that has not landed (a
   cancel lands its record alone: other work is landed first, or taken
   off `main`; the message lists it); the remote `public` (that remote, no
   other) can be read, lists release tags and does not list this one (a
   published release is never cancelled: release the next version and
   roll a channel back); the pre-push hook would let the tag's delete
   through (its verdict, read now, so that a refusal changes nothing);
   CHANGELOG.md has `## vX.Y.Z (date)` and `main` its version commit; the
   commit before that names a version to go back to (a first release is
   not cancelled by the script); and the notes can be moved back, tried
   as a dry run. With a newer release prepared above it (its section
   first under `## Unreleased`), it stops and says to cancel that one
   first: two waiting releases are cancelled the newest first. A
   CHANGELOG.md it cannot read that way, it leaves to you, listing the one
   commit to make by hand (with the message the script gives its own);
   `--cancel` run again then finds it.
2. It makes one commit ("Cancel vX.Y.Z: never published; what it held goes
   to the next release") that leaves `## vX.Y.Z (cancelled)` in
   CHANGELOG.md, with a line under it, and gives what the release held to
   the next one: its notes under `## Unreleased` (the sections of a name
   merged), each of its `Fixed in` lines in docs/troubleshooting.md back
   to unreleased, docs/upgrading.md's `### vX.Y.Z` into `### Unreleased`,
   and the version lines of both packages (the plugin's `taxjson>=` floor
   too) back to what they said before its version commit.
3. It runs the checks that read those lines on it, here:
   `scripts/ci.sh --release-edits` (the consistency check and the tests
   that read CHANGELOG.md, the troubleshooting and upgrade pages and the
   versions; minutes). The tag is still on origin meanwhile. Should they
   fail, nothing else happens: the tag stays, the record stays on local
   `main`; fix what failed in a commit on top and run `--cancel` again (or
   take the record back: `git reset --keep HEAD~1`).
4. Then it deletes the tag from the dev repo at once, through the pre-push
   hook (run whether it is installed or not; the hook allows this delete
   and no other: "The tag guard", below), reading the public repo just
   before and again after. **The window**: from the command until the
   checks of step 3 end, the tag is on origin, and a publisher run whose
   wait is over can publish the release. If it did (the public repo has
   the tag before the delete, or right after it), the tag stays (or is put
   back) on origin and the cancel stops: the release is out, and the
   message names the `git reset --keep` that takes the record back (it has
   not landed). A delete that fails leaves the tag and the record here,
   nothing landed: `--cancel` again once what refused it is fixed.
5. Then the record lands through `house land`, as a version commit
   lands (with any commit made on top of it, a fix for a failed check). The
   tag is gone by then, so the publisher drops the version for good
   whatever happens to the landing. A landing that fails, or still waits on
   its pull request, leaves the record on local `main`: `--cancel` again
   lands it (once the pull request has merged and `git pull --rebase`, it
   says the cancel is done). Once it has landed, the public repo is read
   one last time: a publisher run that had taken the tag before it went
   (in flight at the delete) can publish it while the record lands; the
   cancel then puts the tag back from this clone's copy and names the
   `git revert` of the record. That copy is kept aside from the delete
   until the cancel is done, under `refs/taxjson/cancelled/vX.Y.Z`, not
   `refs/tags/`: no tag listing, no `git describe` (the next `--prepare`'s
   last release), no bare clone (the cut's live check) and no tag push sees
   the cancelled version as a release, even when the owner goes on before
   `--cancel` has said the cancel is done. Another clone that fetched the
   tag before the cancel keeps it under `refs/tags/` (a fetch never removes
   a tag): its `--prepare` and its cut move it aside first, to
   `refs/taxjson/cancelled/vX.Y.Z`, and say so with its object id ("Moved the
   local tag vX.Y.Z (…) aside", `drop_cancelled_tags`, backlog TJ-5865),
   once they have read that neither origin nor the public repo has it.
   While origin still has that tag the cancel is not done; while the public
   repo has it the release published after all (a publisher run in flight at
   the delete); either, or a remote that cannot be read, refuses, nothing
   changed and the tag kept, naming `--cancel` (which, for a publish, puts
   the tag back on origin and names the revert of the record).

Run again, `--cancel` goes on from what origin holds: the record on
`origin/main` and the tag gone, it says the cancel is done; the record on
`origin/main` and the tag still there, it deletes the tag and does nothing
else (whatever local `main` holds besides); the record here alone, it
checks it and deletes the tag while the tag is on origin, then lands it.
When the public repo has the release and a record says it was cancelled
(a publish the cancel could not see, as when the public repo could not
be read after the delete), it stops as in step 4: it puts the tag back on
origin from this clone's when origin lacks it, and names the
`git revert` of a record that has landed, or the `git reset --keep` of one
that has not.

Every reader of the CHANGELOG's release headings takes
`## vX.Y.Z (cancelled)` for no release (backlog TJ-5830):
`scripts/release-notes.sh`, `scripts/check-consistency.sh`, and the
suite's readers through `tests/_support/release_changelog.py` (the JSON
contract's newest release, the knowledge pack's releases, the drift and
docs checks); the docs check of the newest tag's section passes over a
tag of a version the CHANGELOG records as cancelled (the clone keeps it).

The version is then gone for good: the publisher never publishes a
release it has cancelled, even tagged again, and `--prepare` and the cut
refuse a version CHANGELOG.md records as cancelled, naming the next free
one (the patch after every release tag and every cancelled version, by
their numbers: `next_version` of `scripts/release-versions.sh`, the one
copy of the version rules, which also finds a version's version commit:
backlog TJ-5832).
Release what the cancelled release held under that version:
`scripts/release.sh vN --prepare`. If a feature in the `FEATURES` of
`src/taxjson/lib/requires.py` named the cancelled version, the prepare
says to name the new one. The digest issue's `reject` label and the
publisher's hold stop a release too, but leave its tag on the dev repo
until it is cancelled (a newer release supersedes it).

### Reusing a PASS

The full gate is the slow part of a release, and it is often run on the
very commit being released just before (in a fresh clone, as AGENTS.md
asks). `scripts/ci.sh` records every full PASS (default, `--nightly` or
`--mutation` mode; never `--quick`) by the exact tree it tested:
`~/.cache/taxjson-gate/<tree>.<mode>.py<version>.pass` (owner-only;
`TAXJSON_GATE_CACHE` names another folder; `scripts/gate-record.sh`
writes and finds them). A record is written only when the working tree
was clean — nothing modified, nothing untracked — when the gate started
and still is, at the same tree, when it ends, and only when the gate
imported this tree's own `src/taxjson` (not one that `PYTHONPATH` or
another install put first). The tree hash, not the commit, is the key:
a fresh clone of the same commit, or a rebased commit with the same
content, finds it.

`scripts/release.sh --prepare` looks for a record of the tree it is about to
release (`git rev-parse HEAD^{tree}`, before its own edits), made on
the same Python version (`$PYTHON`, else `venv/bin/python3`), no older
than `--gate-max-age DAYS` (default 7). The tree it tags is not that
tree: it has the release's own edits (the CHANGELOG heading, the
playbook's `Fixed in` tags, the upgrade notes' heading, both
`pyproject.toml` versions and the plugin's `taxjson>=` floor). So before
reusing the record it proves those are the only differences
(`release_edits_only`): no file but those five is changed or untracked,
and each of the five equals the gated tree's copy once exactly those
lines are masked. A file the troubleshooting move changed is compared
with the move made again on a copy of the gated tree instead, and must be
a page (a link the move rewrote in code runs the full gate). Then, instead of
the full gate, it runs `scripts/ci.sh --release-edits` — the
consistency check and every test module that reads one of those lines
(a module that names `CHANGELOG`, `troubleshooting.md`, `pyproject`,
the installed version...; seconds) — and prints the record it reused:

```
== gate: reusing the PASS of tree 1a2b3c4d5e6f — ~/.cache/taxjson-gate/... (default gate, Python 3.12.3, passed 2026-10-09T12:00:00Z); --fresh-gate runs it again ==
```

With no record, an older one, another Python, or any other change in
the tree, it runs the full gate as before. `--fresh-gate` always runs
it. The cut runs no local gate. A typical release is then: run the gate
in a fresh clone of `main` with that clone's own code first on the path
— `PYTHONPATH=$PWD/src PYTHON=<the dev venv's python> scripts/ci.sh`
(a few minutes; without `PYTHONPATH` the dev venv's editable install
would test the dev clone's code, and no record is written) — then
`scripts/release.sh vX.Y.Z --prepare` in the dev clone, which reuses that
PASS, and `scripts/release.sh vX.Y.Z` once GitHub CI is green.

One tag covers both distributions: the core (`taxjson`) and the broker-fetch plugin (`taxjson-fetch`, `packages/taxjson-fetch`), which the installer installs by default from the same checkout (`--without-fetch` leaves it out). To publish wheels as well, build each from the tagged tree — `python -m build` and `python -m build packages/taxjson-fetch` — and upload both.

Semantic versioning, applied to tax output. From 1.0.0 a major release is the only one that changes what [upgrading.md's "What 1.0.0 keeps"](upgrading.md#what-100-keeps) lists: a `--json` output's `schema_version` raised (a key renamed, moved or removed, a value whose type or meaning changes), a command, flag or `taxjson.toml` key removed or renamed, an exit code whose meaning changes, a change to the format of the `filed/<year>.json` locks (or of another file that list names) beyond an added key, or a name `pipeline/plugin_api.py` exports removed; each with its line in docs/upgrading.md. A change that alters any filed number for an already-supported input is at least a minor bump and gets a CHANGELOG entry that names the rule and the direction of the change. Parser additions, new commands, flags and keys, a key added to a `--json` output (its `schema_version` stays), and report-text changes are minor; documentation and internal refactors are patch.

## The tag guard

Never `git push --tags`: `scripts/release.sh` pushes the one tag, by name, and `scripts/promote.sh` its fast-lane tag. The `pre-push` hook (`scripts/hooks/pre-push`, installed by `scripts/dev-setup.sh`) refuses a push that carries any tag that is not named `vX.Y.Z` or `channels-YYYYMMDDTHHMMSSZ`, is a lightweight tag, or points at a commit that is not on the remote's `main` (or on the `main` the same push sends), and every push that moves a tag. It refuses every tag delete but one: the release tag `scripts/release.sh vX.Y.Z --cancel` names for its own push (`TAXJSON_RELEASE_CANCEL`), to a remote other than `public`, when the remote `public` (that remote alone: no setting points the check elsewhere) can be read, lists release tags and does not list that one, and every address of that remote is the public repository `publish.toml` names (`public = "owner/name"`, on GitHub; backlog TJ-5731). A published release's tag, a fast-lane tag and a release tag deleted by hand are refused, and so is every delete when the remote `public` is missing, cannot be read, lists no release tag or is not publish.toml's repository (an empty repo, or one that is not the public repo, cannot tell a published release from one that is not). Not read: a `url.<base>.insteadOf` rule in a git config that rewrites that address still sends the hook's reading of `public` elsewhere (backlog TJ-5744). The cancel needs the script, not a delete by hand, because it also records the cancel in CHANGELOG.md: without that record the version would look prepared to `scripts/promote.sh` and `--prepare`. On the public repo, rulesets let only the publisher's deploy key update `main` or create a `v*` tag, refuse moving or deleting a `v*` tag, and refuse creating the old pre-release tag ranges; and releases are immutable (below). The dev repo is private and has no rulesets (rulesets on private repositories need a paid plan): the hook and the publisher, which ignores any tag that is not a newer release or a fast-lane tag, are its checks.

`scripts/dev-setup.sh` (or `scripts/dev-setup.sh --hook-only`) installs the hook into the clone's own hooks folder (`git rev-parse --git-common-dir`/hooks, shared by every worktree; the installed file runs the pushing worktree's own `scripts/hooks/pre-push`). It does so even when a global `core.hooksPath` is set — git then runs that folder's `pre-push` instead — and says whether that global hook chains to the clone's own (one that runs `"$(git rev-parse --git-common-dir)/hooks/pre-push"` does); when it does not, it warns that the guard will not run.

## Immutable releases

Immutable releases are on for the repository. GitHub's own documentation
(<https://docs.github.com/en/code-security/supply-chain-security/understanding-your-software-supply-chain/immutable-releases>)
says what that locks: "Only the assets and tag are locked." A published
release's **assets** cannot be modified or deleted, and its **tag** is
locked to its commit and cannot be changed or deleted while the release
exists. Its **title and release notes stay editable** ("You can still
edit the title and release notes of a published immutable release"), as
does whether it is marked pre-release or latest. The release itself can
be deleted; then the tag can be deleted too, but "you cannot reuse the
same tag name" — that version number is gone for good. (Earlier versions
of this page, the scripts and SECURITY.md said the notes could never be
edited: that was wrong.)

## main takes pull requests only

Every change reaches the dev repo's `main` through a pull request whose
checks passed, whoever or whatever made it. `house land` is how the
maintainer's own commits land (and how `scripts/release.sh --prepare` and
`scripts/promote.sh` publish `main`):

```bash
git commit -m "…"           # on main, as before
house land                  # a pull request; rebase-merged once its checks pass
```

`house` is the maintainer's shared command for all of their repositories
(`house land --help` has the options and the exit codes), installed on
the maintainer's machine and not part of taxjson; `house.toml` is what
this repository tells it. The two scripts refuse, before they change
anything, on a machine without it.

It refuses (exit 2) off `main`, behind `origin/main` (pull --rebase
first) or when this repository's `land` hook refuses: `scripts/hooks/land`
(`[hooks]` in `house.toml`), the pre-push PII gate, run through `bash` on
exactly what the landing publishes. Then it pushes the new
commits as a branch `land/<time>-<sha>`, opens the pull request (title:
the commit subject; body: the subjects), waits for every check and
rebase-merges it once all have passed — if `origin`'s `main` is still the
commit it pushed on. (Should `main` move in the moment between its last
look and the merge, it warns that the commits did not land on the commit
they were checked on: run the gate on `main`.) It waits (`--timeout`, 60
minutes; `--no-wait` returns once the pull request is open, and nothing
merges it by itself: merge it once its checks pass, as the message says)
and brings local `main` to what landed
(`git pull --rebase --autostash`: the rebase merge gave the commits new
ids, and the local copies drop out). A failed check (exit 1) closes the
pull request and deletes its branch, so nothing merges later behind your
back; the commits stay on local `main` to fix and land again. When GitHub
refuses that (an outage), the message says the pull request is still open
and how to close it. A `main` that moved on while the checks ran (another
pull request merged, a promote from another clone, a merge on the web)
ends the same way (exit 1): `git pull --rebase`, run the gate again, and
land again. Exit 3: still waiting at the timeout; the pull request stays
open. Never `git push --no-verify`, and never push `main` straight: there
is no switch for it ("Emergencies" below has the way for those).

**Why a rebase merge**, not a merge commit or a squash:

- **What lands is what was gated.** `house land` pushes only when `main` has
  not moved on and merges only while it still has not, so the rebase
  replays the commits unchanged onto the base they were gated on: after a
  landing, `main`'s tip is the very tree the local gate and the pull
  request's CI passed, each landed commit keeps the tree it had locally,
  and a gate record (keyed by tree, "Reusing a PASS") still applies to it.
- **A linear `main`**, with no merge commit whose resolution could add
  content neither parent had (the merge case the PII gate had to learn).
- **CI on the version commit itself.** GitHub runs `tests.yml` on the head
  of each push to `main`, and the release cut tags only a version commit
  whose own push passed (`scripts/github-ci.sh`). A rebase merge of
  `release.sh --prepare`'s one-commit pull request makes the version
  commit that head; a merge commit would be the head instead.
- **Each commit keeps its own message**, unlike a squash, and `git bisect`
  stays precise. Squashing is the public side's job: the publisher
  (`mode = "squash"` in `publish.toml`) publishes each release as one
  commit of the tagged tree, so the dev history's commits, messages and
  branches never reach the public repo either way, and keeping every
  commit here costs nothing public.

The cost: the landed commits get new ids, hence the `git pull --rebase`
and `release.sh` finding the version commit by content.

GitHub holds the dev repo to this: the publish kit's rule on `main`
(`kit-dev-main`, under Settings → Rules → Rulesets) takes pull requests
only, merged by rebase, with the checks it names passed on a branch that is
up to date with `main`. It is never deleted or force-pushed, and nobody may
bypass the rule. Every `tests.yml` job that runs on a pull request runs
on every one (no path filter, no `if:` that skips one), so a check that
should have run is never simply missing from the wait
(`tests/features/repo_checks/test_release_and_ci_hardening.py`).

**A change to channels.json alone** (a promote) still runs every job, but
the suite jobs (both `test` cells and `test-extras`) skip the suite
inside: their first step after the checkout, `scripts/ci-scope.sh` (the
base commit's copy: "Which copy of the script runs", below), says
`code=no` only for a pull request or a push whose one change against its
base (the pull request's base, the push's `before`) is `channels.json`
modified in place; then only the `channels.json` tests run
(`scripts/ci-scope.sh --tests`: the real file parsed and held to the
order rule, the channel page on the checkout, `check-consistency.sh`'s
channel checks), and the log says "only channels.json changed against
BASE: the suite ran on BASE (its pull request's run or its push run);
here only the channels tests run". Anything else — another file, a
rename, an added or deleted file, a mode change, no usable base, a
schedule or a manual run, an error in that step — runs the suite (or, on
the push of a landing, nothing again: below): its steps are gated on
`code != 'no' && code != 'tested'`, so no answer, and any other answer,
runs them. Lint, the gates job (`check-consistency.sh`, which checks that
the releases `channels.json` names are tags and that beta is not behind
stable), the secrets scan, the commit scan, kit-checks and `house doctor`
run in full. It
is safe because the tree under test is the base's tree with
`channels.json` changed: `main` takes only pull requests merged onto the
base their checks ran on, so the base's code passed the suite in its pull
request's run (and again in its push run, unless that push was tested by
its pull request: below), and none of that code changed. A channels-only
run proves nothing new about code, and nothing asks it to: the release
cut and promote check the push run of a version commit, which changes
more than `channels.json`, so its run is never a channels-only one: it is
the full one, or a `tested` one whose pull request's run was the full one
on that very tree (below).

**The push of a landing** runs every job too, but the suite jobs do not
run the suite again on the tree the pull request's run just passed (it
took 40 to 60 minutes on the dev repo's two runners, and a promote's pull
request queued behind it). For a push — never a pull request — of more
than `channels.json`, `scripts/ci-scope.sh` says `code=tested` when all
of these hold:

- GitHub names exactly one merged pull request into `main`, among the 20
  newest, whose merge commit is the pushed commit (`gh pr list`: picked
  by that commit id, not by a search);
- that pull request's head commit, fetched into the checkout, has the
  pushed commit's tree;
- the push's `before` is an ancestor of that head commit, so the merge
  the pull request's run tested had that tree too (a shallow checkout is
  deepened to see it, to 101 commits at most);
- `tests.yml` ran on that head commit for a pull request (`gh run list`):
  every run listed is of that commit, of a pull request and of the
  workflow named `tests` (checked in the answer, not left to gh's
  filters), none is listed twice, and every one completed with success.

Then one step prints "this exact tree passed tests.yml in pull request
#N's run ID (its address): the suite is not run again", and the scope
step's log shows what it saw: the pull request, the two commits, the
tree, the run. Lint, the gates job, the secrets scan, the commit scan and
kit-checks run in full on every push.

Anything else is the full run: no such pull request (a direct push; every
push to the public repo, which the publisher makes through no pull
request) or two; another tree (`main` moved between the checks and the
merge, or GitHub names a head that is not what landed); a base the head
does not hold; a run that failed, was cancelled or is still going — an
earlier pull request's failed run on the same commit counts, so a commit
landed again as it is after a failed check runs in full; a run listed
twice or of another workflow; no `gh`, `python3` or `timeout`; a `gh`
that fails, has not answered after a minute (it is stopped then, and
killed five seconds later if it goes on) or answers with anything but the
JSON asked for; a fetch that fails or has not ended after two minutes; no
token. Any doubt is a full run, and the scope step's log says which: what
`git` or `gh` said of a failure is there, each line behind
`ci-scope: git: ` or `ci-scope: gh: ` (no line of theirs starts a line of
the log, where one that starts with `::` is a command to the runner).

For the two questions, and to fetch the pull request's head from the
private dev repo (the checkout keeps no credential), the scope step alone
is given the job's token, and on a push alone
(`GH_TOKEN: ${{ github.event_name == 'push' && github.token || '' }}`: a
pull request's run asks GitHub nothing); the script hands it to git for
github.com only, through the environment. The two suite jobs' token may
read pull requests and Actions runs (their own `permissions:`:
`contents`, `pull-requests` and `actions`, all `read`); every other job
keeps the workflow's `contents: read`, and nothing may write.

It is safe because the files are the same: the pull request's run tested
the merge of its head into `main` as `main` was then, which is the head's
own tree when that `main` is an ancestor of the head, and the rebase
merge gave the pushed commit that very tree — what `house land` arranges
("What lands is what was gated", above), checked here rather than
trusted. Two things it rests on are not checked by the script, and are
the flow's to keep:

- **`main` never rewinds.** The script checks that the push's `before`,
  `main` just before the landing, is an ancestor of the head; `main` as
  it was when the run tested the merge is one too only because `main`
  moves forward alone. A force-push that moved `main` back between the
  run and the merge could leave a run that tested the head merged with
  commits `main` no longer has: another tree. `house land` never
  force-pushes `main`, and nothing else should.
- **`main` takes nothing but landings**, each merged onto the base its
  checks ran on. Then the pull request's run and the push compare against
  the same base, so a run that ran the channels tests alone (`code=no`)
  is a push that says `code=no` too, never `tested`. A commit pushed
  straight to `main` (nothing here does, and nothing should) while
  a pull request whose branch already holds that commit is open breaks
  that, if the pull request is then merged by hand: its run compared
  against the older `main` and may have been a channels-only one, while
  the push's diff, against the pushed commit, is more, and `tested` would
  rest on a run that did not run the suite. `house land` closes a pull
  request whose `main` moved while its checks ran; before merging one by
  hand ("Emergencies" below), see that its branch is up to date with
  `main`.

The release cut and promote read the push run's conclusion on the version
commit as before (`scripts/github-ci.sh`): that run is the full one, or a
`tested` one, and then the version commit's tree passed the full suite on
its pull request (`tests/features/repo_checks/test_ci_scope_script.py`,
`TestTestedByItsPullRequest`;
`tests/features/repo_checks/test_release_and_ci_hardening.py`,
`TestChannelsOnlyFastPath`, `TestScopeStepRuns`).

**Which copy of the script runs.** The scope step runs the base commit's
copy of `scripts/ci-scope.sh`, so a change cannot weaken the check it is
judged by. On a pull request it runs that copy or none: when the base's
copy cannot be read (a base the checkout, two commits deep, lacks; a base
with no such script), the step gives no answer and the suite runs — the
pull request's own copy never judges it. On a push of one commit the base
is in the checkout, so a change to these rules takes effect from the push
after the one that lands it. A landing of several commits, whose `before`
a fresh checkout lacks, runs the pushed commit's own copy at once —
unless the runner kept its workspace between runs (the dev repo's own
runner does) and that `before` is still there from an earlier run: then
the base's copy runs there too, the safe direction (the rules as they
were, once more). The step's log says which: "scope script: the base
commit's", "this commit's (the base's cannot be read)" or "none (the
base's cannot be read, and a pull request's own copy never judges it): no
answer, the suite runs".

The nightly run (the whole matrix plus the deep fuzz) and the privacy
watch (daily) are not part of the checks a landing waits for, and both
run on the public repo only. The dev repo is private, and
GitHub's runners for private repos are billed by the minute: a nightly
run there would use more than a month's included minutes, and each
landing ran the matrix twice (once, now that the push of a landing takes
its pull request's run). So the dev repo's jobs run on its own
self-hosted runner (label `taxjson-dev`: the maintainer's machine, as a
user of its own, set up with the publish kit's `runner/setup.sh`), and
the public repo's on GitHub's. Each job installs into a fresh virtualenv,
since a self-hosted runner keeps its Python between jobs.

### Emergencies

- **A broken `main` that blocks every pull request** (or GitHub Actions
  down while a fix must ship): run the gate here (`scripts/ci.sh`), then
  open the pull request without waiting, `house land --no-wait` (the PII
  gate still runs). GitHub refuses to merge it without its checks, so the
  owner turns the rule off on the dev repo's page (Settings → Rules →
  Rulesets, `kit-dev-main`, Disabled). Merge it by hand:
  `gh pr merge <its address> --rebase --delete-branch`, then
  `git pull --rebase`. Then the owner turns the rule on again (Active);
  `kit doctor` reports it for as long as it is off. **Say so in the commit
  message** ("merged without its checks: <why>"). The change is then still a
  pull request, with what its checks said beside it. A release still needs
  green CI on its version commit; there is no way around that but waiting.
- **A bad release:** roll back first, then fix. Promote the previous good
  release (`scripts/promote.sh vA.B.C`; "Rolling back", below), then
  prepare and cut the fix (`scripts/release.sh vA.B.D --prepare`, then
  `scripts/release.sh vA.B.D`), so that its version commit carries the
  rollback, and promote the fix once it has published, its live install
  has passed and it has held up. In
  any order nothing is refused: a fix prepared or cut before the rollback
  publishes with the public `channels.json`, so it never undoes the
  rollback (backlog TJ-5863; kit-v15 and later). A bad release is not
  edited.
- **A release that must not publish:** during its wait,
  `scripts/release.sh vX.Y.Z --cancel` (two waiting: the newest first;
  "Cancelling a release that has not published", above). The label
  `reject` on its digest issue in the publisher, or the publisher's hold,
  stops it too, but leaves its tag on the dev repo until it is cancelled.
  Never delete the tag by hand: the pre-push hook refuses it.
- **Something private leaked into a release** — see the next section.

### Something private leaked into a release

First, if it is a credential: **revoke and rotate it now.** Removing it
from GitHub does not un-publish it (clones, forks, caches); rotation does.

- **In the release notes (or the title):** edit them —
  `gh release edit vX.Y.Z --notes-file fixed.md` — an immutable release's
  title and notes stay editable; only its assets and tag are locked. Then
  `scripts/check-public.sh` must come back clean.
- **In an issue, pull request or comment:** edit or delete it on GitHub,
  and delete the old revision from its edit history (the "edited"
  menu → the revision → "Delete revision from history"); a pull request's
  title and body too.
- **In a file of a published release:** the public history must be
  rewritten, and every release whose tree holds the value is lost (dev
  commit messages never reach the public repo: each release is one commit
  with a fixed message). First set the publisher's hold, so nothing
  publishes meanwhile, and remove the value on the dev `main`. Then:
  - **When the public repo has no forks**, recreate it rather than rewrite
    it (no wait on GitHub Support): make it private and rename it (it
    stays, frozen, never public again), create a new public
    `taxjson/taxjson`, and put it on the publisher again (`kit adopt`:
    deploy key, rulesets, immutable releases). Release the next patch
    version from the clean dev `main`, with `channels.json` naming only
    releases the new repository will have. The cost: GitHub does not let
    an immutable release's tag name be created again, even in the new
    repository, so the current release is re-cut under the next patch
    number (v0.30.0 became v0.30.1 this way on 2026-10-12), and installs
    pinned to an older release must move (docs/troubleshooting.md,
    "channels.json names … but … has no such tag").
  - **When it has forks:**
    1. Move any channel (`stable`, `beta`) that names an affected release
       back to a release before the value (`scripts/promote.sh`), so no
       install is sent to a tag about to disappear.
    2. Delete each affected release (`gh release delete vX.Y.Z --yes`: an
       immutable release can be deleted).
    3. Turn the public repo's tag rulesets off ("release tags: never
       moved or deleted", the publisher's `kit-tags`), delete the tags
       (`gh api -X DELETE repos/taxjson/taxjson/git/refs/tags/vX.Y.Z`),
       and turn them back on.
    4. Turn "protect main" and the publisher's `kit-main` off, rewrite
       the history (`git filter-repo` on a fresh clone; check it with
       `git log --all -S '<value>'`), force-push `main`, and turn both back
       on. The publisher then stops ("the public repo changed outside the
       kit") until `kit accept-public` records the new `main`.
    5. Release the next patch version. The deleted version numbers are
       gone for good.
    6. Ask GitHub Support to remove cached views of the old commits;
       forks and clones keep their copies, which is why step 0 is
       rotation.

## Pinned actions and runners

Every `uses:` in `.github/workflows/` names a full commit SHA with its
release beside it (`actions/checkout@<sha>  # v7.0.1`), and every job runs
on an explicit runner image (`runs-on: ubuntu-24.04`, never
`ubuntu-latest`; the live install also `macos-15`) or, for a job of the dev repo only, its self-hosted
runner's label (`taxjson-dev`): a moved tag or label cannot change what runs, and the
runner image changes only when we choose (GitHub moves `ubuntu-latest` to
Ubuntu 26 from 2026-10-19). The jobs have read-only tokens, a timeout, and
checkouts that keep no credentials. `tests/features/repo_checks/test_release_and_ci_hardening.py`
fails CI when a `uses:` is not a SHA with its version, a runner label is a
`*-latest` one, or a workflow asks for write access.

To move an action, check the upstream release (its notes, and that the
tag is the project's own), then resolve it yourself:

```bash
gh api repos/<owner>/<action>/git/ref/tags/<tag>    # type "tag"? then:
gh api repos/<owner>/<action>/git/tags/<sha>        # .object.sha is the commit
gh api "repos/<owner>/<action>/contents/action.yml?ref=<commit>" --jq .content | base64 -d | grep using:   # node24
```

To move the runner image, change every `runs-on:` and the `os:` matrix,
which renames the matrix checks. The dev repo's rule on `main` requires
them by name, as it does each Python version's, so that pull request cannot
merge while the old names are required: the owner turns the rule off
("Emergencies", above, says where), merges, then gives it the new names with
the publish kit's `kit protect`, which turns it on again.

## Checks on GitHub besides the suite

- **gitleaks** (`secrets (gitleaks)`): the commits a push or pull request
  adds, with the default rules and `.gitleaks.toml`'s exceptions — none
  today; an exception is an exact value for one rule in one file, never
  a word list (one that matched "fake", "example", "synthetic"… hid real
  secrets whose setting name held the word). `scripts/gitleaks-regression.sh`
  proves ordinary secrets are reported whatever they are called. On a
  pull request both the config used to scan and the regression script are
  the **base** commit's copies (the regression runs against the config
  the pull request proposes), so a pull request can neither widen the
  allowlist it is judged by nor weaken the test its new config must pass;
  a new exception lands on `main` before the fixture that needs it.
- **Kit checks** (`kit-checks`, the dev repo only): known-vulnerable pins
  and unsafe code patterns, above.
- **House standards** (`doctor`, `.github/workflows/house.yml`, the dev
  repo only, on every pull request): `house doctor` compares the repository
  with the standards `house.toml` names, and fails on a rule that is
  neither met nor under `[skip]` with its reason, or on a file or function
  that `docs/troubleshooting.md` or `docs/architecture-map.md` names and
  that is gone. The gate runs in `tests.yml`'s jobs, so this is not
  `house check`, which would run it again. `house` comes from a private
  repository used as an action, pinned like every other: a new release of
  the standards changes `standard` in `house.toml` and the pin in one commit,
  which `house follow` writes (`tests/features/repo_checks/test_ci_scripts_and_workflows.py` holds them
  together). `[nightly]` names the nightly mutation check's workflow: on the
  maintainer's machine `house doctor` warns when its newest run on `main` is a
  week old or failed. It never fails for that.
- **Per-commit PII scan** (`pii / new commits`): every commit a pull
  request adds — and, on a push to `main`, every commit from `before` to
  the new head — its patch, message and identities, with the base's
  scanner and the generic patterns.
- **Privacy watch** (`.github/workflows/privacy-watch.yml`, daily on the
  public repo, and by hand): `scripts/check-public.sh --days 2` on
  `taxjson/taxjson` with a read-only token and no
  secrets — the last two days of issues, pull request titles and bodies,
  comments, the reviews of the pull requests updated, and the messages of
  `main`'s commits, and every release note,
  against the generic patterns. A hit fails the run and GitHub e-mails the
  owner; the log shows a masked hint and where. The full scan (private
  lists included) runs on the maintainer's machine before every forward
  promote.
- **Live install** (`.github/workflows/live-install.yml`, on the public
  repo: the publisher's push of a release tag, Mondays, and by hand):
  `scripts/live_install_check.sh --installer install.sh` on a hosted Linux
  and a hosted macOS machine: the checkout's own installer, the tag's on a
  release tag (backlog TJ-5860), with the releases from the public repo, its
  default; no `--repo`, so no `TAXJSON_REPO` is set and the release's own
  `tjs` finds its repository as a user's does (the cut runs the same
  copy of the check, the version commit's, backlog TJ-5880, and passes
  `--repo`, its bare clone of this checkout). In an empty
  home it runs that installer with the real git, pip and network; then:
  - `tjs --version`, `tjs versions --json`, `tjs channels`, `tjs upgrade`
    with nothing newer, a demo project's `tjs run`, and a second release
    beside the first (`tjs install`, `tjs default` there and back, `tjs
    uninstall`);
  - the release's installer shim text against the sha256 recorded for its
    `SHIM_API` (`SHIM_RECORD`), and against every release with that number;
  - in a new home, the newest earlier release that has the version
    commands, installed by its own installer, then its `tjs upgrade
    vX.Y.Z` to this one. This version must answer and compute a demo
    project; the earlier copy must stay installed, answer under
    `TAXJSON_VERSION` and compute too. Then the same from the release
    stable names, when that is another (backlog TJ-5838). `--from`, once
    or more, names the releases instead; `FROM_EXCEPTIONS` skips one,
    with a warning;
  - in a new home, the line with no option (the stable channel);
  - in a new home, `--version` of the release before the copies
    (`--before`, v3.3.0), which has no version commands, so a release that
    has them is built beside it to run them. This home is skipped while the
    line with no option already did the same;
  - then the conversion: an install made by the installer of the last
    release before the copies, the new line over it, and the older folder
    compared byte for byte.

  The job's limit is 125 minutes, for about eleven pip builds (45 minutes
  was set for four); `scripts/promote.sh` waits up to 135 for a run still
  going. The suite's
  installer tests use a made-up repository and a stand-in for pip, so
  this check is the only run of the real thing; the release's cut runs
  it too, on Linux, before it pushes the tag ("Cutting a release"), and
  this workflow adds macOS, after publication. `scripts/promote.sh` moves
  no channel forward to a release until this run, for the publisher's
  push of its tag, has passed on both machines ("What promote does, and
  refuses", above). By hand, against another repository or installer
  file: `scripts/live_install_check.sh --installer install.sh --repo URL`
  (everything happens in a scratch folder with a home of its own; the
  caller's install is never read). Monday's run follows the latest
  channel.
- **Live install, the site's line** (`.github/workflows/live-install-site.yml`,
  on the public repo, the same events): the same check with no
  `--installer`, so the documented line itself, `bash -c "$(curl -fsSL
  https://taxjson.com/install.sh)"`: the website's wrapper, which runs the
  installer of the release stable names (TJ-5610; which installer it runs
  for `--version vX.Y.Z` is the website's to say, TJ-5866). A release tag's
  run reads the installer the site serves at that moment. No gate reads
  this run (backlog TJ-5860): `scripts/promote.sh` says its verdict on a
  line of its own, never waits for it, and moves the channel whatever it
  says.

## Rolling back

Never move or delete a published tag — installers may already have it. Roll the channel back instead: `scripts/promote.sh v0.16.0` (it asks before moving `stable` backwards; the fast lane has no wait, and its tag states the rollback, `rollback stable v0.17.0 → v0.16.0`, as the publisher's gate asks), and new installs on `stable` get the good release again once the publisher has run (start a run by hand to hurry it). A release waiting for the publisher does not hold the rollback back: it publishes with the public `channels.json`, the rolled-back one (backlog TJ-5863; kit-v15 and later). Installs already on the bad release stay there — a channel never moves an install backwards — until the fix ships: fix it on `main` (`house land`), release the next patch (`scripts/release.sh v0.17.1 --prepare`, then `scripts/release.sh v0.17.1`; it publishes after its wait), and promote that. A user who cannot wait goes back to the good release: `tjs upgrade v0.16.0` (or `tjs default v0.16.0` when that copy is still installed).

## Your own install

Develop in the clone (`scripts/dev-setup.sh`, then `source setup.sh`), but run real books on a release: the default copy under `~/.local/share/taxjson-versions`, which `tjs` on your PATH runs through the launcher in `~/.local/bin`. `tjs upgrade vX.Y.Z` puts each new tag there once it is published; the release you were on stays beside it (`tjs default vOLD` goes back, `tjs compare-versions vOLD vNEW` shows what differs; [upgrading.md](upgrading.md#switching-versions)). Typed to the development checkout's own `tjs` (after `source setup.sh`), `tjs upgrade` says so first: the checkout's unreleased installer does the work, and the releases come from the repository the versions folder belongs to (the first time: `TAXJSON_REPO`, else the checkout's `origin`). **A versions folder belongs to one repository** (recorded in `~/.local/share/taxjson-versions/.repository`): the development repository and the public one tag the same release names on different commits (above: the publisher makes its own), so the copies of one are never releases of the other, and a run that names another repository is refused. To run releases of the public repository on a machine that was installed from the development one, either keep both (`TAXJSON_VERSIONS_DIR=/another/folder TAXJSON_REPO=<the other> TAXJSON_BIN=/another/bin bash install.sh`: each folder has its own copies, default and launchers), or remove the versions folder and install again from the other repository (every copy is built again; the projects are untouched). Removing only `.repo`, the mirror, changes nothing of this: it is a cache of what was read. There is no `dev` channel: the public `main` changes only with releases; to try an unreleased fix on real data, run a build of the dev checkout (a `git archive` export, not a clone) from the tax folder. There is no follow-a-channel timer (Hatchabot's `follow-channel.sh`): a tax tool upgrades when you type `tjs upgrade`, not behind your back.
