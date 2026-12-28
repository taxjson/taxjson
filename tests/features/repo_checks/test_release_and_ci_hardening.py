"""Release and CI hardening (v0.28.3, owner-approved 2026-10-10).

- scripts/land.sh: main is published through a pull request, rebase-merged
  once its checks pass (stub gh; the "GitHub" here is a local bare repo).
- Every workflow pins its actions by SHA and its runners by image; only
  release.yml's job may write (the GitHub release, on the public repo).
- Every tests.yml job that runs on a pull request runs on every one
  (land.sh waits for every check).
- gitleaks: no word-list allowlist; scripts/gitleaks-regression.sh proves
  ordinary secrets are reported whatever they are called.
- The daily privacy watch (read-only) and check-public.sh --days.

Every value is synthetic; nothing reaches the network.

Formerly: test_fix_release_hardening
"""
import json
import os
import re
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from _support.release_repo import _Sandbox, _public_api
from _support.release_land_repo import REPO, _LandRepo

WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.yml"))
_GITHUB_ACTIONS_APP = 15368


def _jobs(text):
    """{job id: its block} of a workflow (two-space-indented job ids)."""
    jobs = text[text.index("\njobs:\n"):]
    out = {}
    for b in re.split(r"\n  (?=[a-z][a-z0-9-]*:\n)", jobs)[1:]:
        out[b.split(":", 1)[0]] = b
    return out


SCHEDULE_ON_PUBLIC_ONLY = ("github.event_name != 'schedule' || "
                           "github.repository == 'taxjson/taxjson'")


def _runs_on_every_pull_request(block):
    m = re.search(r"\n    if: (.+)", block)
    return (m is None or "github.event_name == 'pull_request'" in m.group(1)
            or m.group(1) == SCHEDULE_ON_PUBLIC_ONLY)


# The jobs whose suite a change to channels.json alone skips, and a push
# whose tree a merged pull request's run tested (inside the job:
# scripts/ci-scope.sh's answer gates the steps).
FAST_PATH_JOBS = ("test", "test-extras")
SCOPE_BASE = ("BASE: ${{ github.event.pull_request.base.sha || "
              "github.event.before }}")
# The token reaches the scope step on a push alone: a pull request's run
# never asks GitHub anything (ci-scope.sh gives `tested` for a push only).
SCOPE_TOKEN = "GH_TOKEN: ${{ github.event_name == 'push' && github.token || '' }}"
FULL_IF = ("if: steps.scope.outputs.code != 'no' && "
           "steps.scope.outputs.code != 'tested'")
CHANNELS_IF = "if: steps.scope.outputs.code == 'no'"
TESTED_IF = "if: steps.scope.outputs.code == 'tested'"
# What the suite jobs' token may do, and no other job's: read the pull
# requests and the Actions runs, for the scope step's two questions.
SCOPE_PERMISSIONS = {"contents": "read", "pull-requests": "read",
                     "actions": "read"}


def _job_permissions(block):
    """A job's own `permissions:` ({} when it has none)."""
    m = re.search(r"\n    permissions:\n((?:      .+\n)+)", block)
    return dict(re.findall(r"      ([a-z-]+): (\w+)\n", m.group(1))) if m else {}


def _steps(block):
    """The steps of a job block, each its text from `- ` on, comment
    lines left out (a comment above a step ends the step before it)."""
    return ["\n".join(ln for ln in step.split("\n")
                      if not ln.lstrip().startswith("#"))
            for step in block.split("\n      - ")[1:]]


class TestWorkflowPins(unittest.TestCase):
    """Actions by full commit SHA with the release beside it; runners by an
    explicit image, never a moving *-latest label; read-only tokens
    (release.yml's one job excepted: it creates the GitHub release)."""

    def test_every_workflow(self):
        self.assertGreaterEqual(len(WORKFLOWS), 2)
        for wf in WORKFLOWS:
            text = wf.read_text()
            with self.subTest(workflow=wf.name):
                uses = re.findall(r"uses:\s*(\S+)(.*)", text)
                self.assertTrue(uses)
                for ref, rest in uses:
                    self.assertRegex(ref, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$",
                                     ref)
                    self.assertRegex(rest, r"^\s+#\s*v\d+(\.\d+)*\s*$", ref)
                labels = re.findall(r"runs-on:\s*(.+)", text)
                labels += [v for m in re.findall(r"\n\s+os: \[(.*)\]", text)
                           for v in m.split(",")]
                self.assertTrue(labels)
                for lab in labels:
                    lab = lab.strip().strip('"\'')
                    self.assertNotRegex(lab, r"-latest$", lab)
                    if not lab.startswith("${{") and lab != "taxjson-dev":
                        self.assertRegex(
                            lab, r"^(ubuntu-\d\d\.\d\d|macos-\d\d)$", lab)
                self.assertRegex(text, r"\npermissions:\n  contents: read\n")
                if wf.name == "release.yml":
                    text = text.replace(
                        "\n    permissions:\n      contents: write\n", "\n", 1)
                self.assertNotRegex(text, r":\s*write\b")
                for job, block in _jobs(text).items():
                    # (a number, or one for the public repo and one for the
                    # dev repo's runner: tests.yml's suite jobs, TJ-5869)
                    self.assertRegex(block, r"\n    timeout-minutes: (?:\d+|\$\{\{ github\.repository == "
                                            r"'taxjson/taxjson' && \d+ \|\| \d+ \}\})\n", job)
                    for step in block.split("\n      - "):
                        if "uses: actions/checkout@" in step:
                            self.assertIn("persist-credentials: false", step,
                                          job)

    def test_actions_run_on_node24_releases(self):
        # The releases whose action.yml says `using: node24` (checked
        # against the actions' own tags, 2026-10-10; setup-python 2026-12-27).
        text = "".join(wf.read_text() for wf in WORKFLOWS)
        for ref in re.findall(r"uses:\s*(actions/checkout@\S+)", text):
            self.assertEqual(ref, "actions/checkout@"
                             "3d3c42e5aac5ba805825da76410c181273ba90b1")
        for ref in re.findall(r"uses:\s*(actions/setup-python@\S+)", text):
            self.assertEqual(ref, "actions/setup-python@"
                             "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0")


class TestRunners(unittest.TestCase):
    """The dev repo is private, so its CI runs on its own self-hosted runner
    (label taxjson-dev) and draws no Actions minutes; the public repo's runs
    on GitHub's runners, never on the maintainer's machine. A self-hosted
    runner keeps its Python between jobs, so every job installs into a
    fresh virtualenv."""

    PUBLIC_OR_DEV = ("${{ github.repository == 'taxjson/taxjson' && "
                     "'ubuntu-24.04' || 'taxjson-dev' }}")
    MATRIX_OR_DEV = ("${{ github.repository == 'taxjson/taxjson' && "
                     "matrix.os || 'taxjson-dev' }}")

    def test_tests_yml_runs_on_the_dev_runner_only_in_the_dev_repo(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        for job, block in _jobs(wf).items():
            labels = re.findall(r"\n    runs-on: (.+)", block)
            self.assertEqual(len(labels), 1, job)
            self.assertIn(labels[0], (self.PUBLIC_OR_DEV, self.MATRIX_OR_DEV), job)
        self.assertIn("\n        os: [ubuntu-24.04]\n", wf)

    def test_the_hosted_suite_jobs_have_room(self):
        """Backlog TJ-5869: the suite takes about an hour on GitHub's 4-core
        runners and its jobs' limit was 60 minutes: the public repo's run
        was cancelled or failed at the limit on every push and night. The
        suite jobs allow 120 minutes there; the dev repo's runner, 60."""
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        jobs = _jobs(wf)
        for job in ("test", "test-extras"):
            with self.subTest(job=job):
                self.assertIn("\n    timeout-minutes: ${{ github.repository == 'taxjson/taxjson' && 120 || 60 }}\n",
                              jobs[job])

    def test_public_only_workflows_use_hosted_runners(self):
        for name in ("release.yml", "privacy-watch.yml",
                     "live-install.yml", "live-install-site.yml"):
            wf = (REPO / ".github" / "workflows" / name).read_text()
            self.assertNotIn("taxjson-dev", wf, name)
            self.assertNotIn("self-hosted", wf, name)

    def test_installs_go_into_a_fresh_virtualenv(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        for job, block in _jobs(wf).items():
            if "pip install" not in block:
                continue
            venv = block.find('python -m venv "$RUNNER_TEMP/venv"')
            self.assertGreater(venv, block.find("uses: actions/setup-python@"), job)
            self.assertLess(venv, block.find("pip install"), job)
            self.assertIn('echo "$RUNNER_TEMP/venv/bin" >> "$GITHUB_PATH"', block, job)


class TestEveryPullRequestCheck(unittest.TestCase):
    """scripts/land.sh merges once every check of the pull request has
    passed: each tests.yml job that runs on a pull request runs on every
    one (no path filter, no `if:` that skips one), so a check that should
    have run is never simply missing."""

    def test_no_pull_request_check_is_skipped(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        on = wf[wf.index("\non:\n"):wf.index("\npermissions:")]
        self.assertIn("\n  pull_request:\n", on)
        self.assertNotRegex(on, r"\n\s+paths(-ignore)?:",
                            "a path filter can skip a check")
        on_pr = {job for job, block in _jobs(wf).items()
                 if _runs_on_every_pull_request(block)}
        for job in ("lint", "gates", "secrets", "pr-commits", "test"):
            self.assertIn(job, on_pr)

    def test_schedule_runs_on_the_public_repo_only(self):
        # The dev repo is private: its runners are billed by the minute,
        # and a nightly run of the whole matrix there would use more than
        # a month's included minutes. Every job skips the schedule except
        # on the public repo (pull-request- or push-only jobs never see it).
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        self.assertIn("\n  schedule:\n", wf)
        for job, block in _jobs(wf).items():
            cond = re.search(r"\n    if: (.+)", block)
            self.assertIsNotNone(cond, f"{job} runs on the dev repo's schedule")
            cond = cond.group(1)
            self.assertTrue(
                cond == SCHEDULE_ON_PUBLIC_ONLY
                or "github.repository == 'taxjson/taxjson'" in cond
                or "schedule" not in cond and "workflow_dispatch" not in cond,
                f"{job}: {cond}")

    def test_the_suite_jobs_run_on_every_pull_request_too(self):
        # The channels-only fast path lives inside them, never as a skip.
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        jobs = _jobs(wf)
        for job in FAST_PATH_JOBS:
            self.assertEqual(re.search(r"\n    if: (.+)", jobs[job]).group(1),
                             SCHEDULE_ON_PUBLIC_ONLY, job)

    def test_pii_commit_scan_runs_on_pushes_to_main_too(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        job = _jobs(wf)["pr-commits"]
        self.assertIn("if: github.event_name == 'pull_request' || "
                      "github.event_name == 'push'", job)
        self.assertIn("BASE_SHA: ${{ github.event.pull_request.base.sha || "
                      "github.event.before }}", job)
        self.assertIn('git show "$BASE_SHA:scripts/check-pii.sh"', job)
        self.assertIn('range="$HEAD_SHA^!"', job)


class TestChannelsOnlyFastPath(unittest.TestCase):
    """A promote changes channels.json alone, and the suite used to take
    half an hour on it; and the push of a landing ran the suite again on
    the very tree its pull request's run had just passed. The suite jobs
    keep running on every pull request (above); inside each, the first
    step after the checkout is the scope (scripts/ci-scope.sh, tested in
    features.repo_checks.test_ci_scope_script), and every later step runs
    on its answer: the suite unless it said `code=no` or `code=tested`
    (no answer, or any other, runs it), the channels.json tests only on
    `no`, a line naming the pull request and its run only on `tested`.
    Only the setup the channels tests need runs either way. The scope step
    alone has a token, on a push alone, and the suite jobs alone may read
    pull requests and runs with it. The other jobs (lint, the gates,
    secrets, the commit scan) run in full. What the scope step itself
    runs: TestScopeStepRuns."""

    ALWAYS = ("uses: actions/setup-python@", "name: A fresh virtualenv")

    def setUp(self):
        self.wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        self.jobs = _jobs(self.wf)

    def test_the_scope_is_the_first_step_after_the_checkout(self):
        for job in FAST_PATH_JOBS:
            with self.subTest(job=job):
                steps = _steps(self.jobs[job])
                self.assertIn("uses: actions/checkout@", steps[0])
                self.assertIn("fetch-depth: 2", steps[0])      # the base, mostly
                scope = steps[1]
                self.assertIn("name: Scope (the suite, only channels.json "
                              "changed, or tested by its pull request)", scope)
                self.assertIn("\n        id: scope\n", scope)
                # An error in the scope is no answer: the suite runs.
                self.assertIn("\n        continue-on-error: true\n", scope)
                self.assertNotIn("\n        if:", scope)
                self.assertIn("EVENT: ${{ github.event_name }}", scope)
                self.assertIn(SCOPE_BASE, scope)
                # The token for its questions to GitHub: in its env only.
                self.assertIn("\n          " + SCOPE_TOKEN + "\n",
                              scope[scope.index("\n        env:\n"):
                                    scope.index("\n        run: |")] + "\n")
                run = scope[scope.index("run: |"):]
                self.assertNotIn("${{", run)        # event data only via env
                # The base commit's copy of the script when it has one
                # (TestScopeStepRuns runs the block: which copy, when).
                self.assertIn('git show "$BASE:scripts/ci-scope.sh" > "$s"', run)
                self.assertIn('bash "$s" "$EVENT" "$BASE" >> "$GITHUB_OUTPUT"', run)

    def test_every_later_step_runs_on_the_scope(self):
        for job in FAST_PATH_JOBS:
            with self.subTest(job=job):
                steps = _steps(self.jobs[job])[2:]
                full, channels, tested = [], [], []
                on = {FULL_IF: full, CHANNELS_IF: channels, TESTED_IF: tested}
                for step in steps:
                    ifs = re.findall(r"\n        if: (.+)", step)
                    if any(a in step for a in self.ALWAYS):
                        self.assertEqual(ifs, [], step)
                        self.assertNotIn("pip install", step)
                        continue
                    self.assertEqual(len(ifs), 1, step)
                    self.assertIn("if: " + ifs[0], on, step)
                    on["if: " + ifs[0]].append(step)
                # The suite, and every install, only when code changed and
                # no pull request's run tested this tree.
                self.assertTrue(any("python scripts/run_tests_parallel.py" in s
                                    for s in full), job)
                for step in steps:
                    if "pip install" in step or "run_tests_parallel" in step:
                        self.assertIn(step, full)
                self.assertEqual(len(channels), 1, job)
                run = channels[0]
                self.assertIn(SCOPE_BASE, run)
                self.assertIn('echo "only channels.json changed against $BASE: '
                              "the suite ran on $BASE (its pull request's run "
                              'or its push run); here only the channels tests '
                              'run"', run)
                self.assertIn("bash scripts/ci-scope.sh --tests", run)
                self.assertIn("python -m unittest -v _hermetic $tests", run)
                self.assertNotIn("${{", run[run.index("run: |"):])
                # Tested by its pull request: one step, which only says so.
                self.assertEqual(len(tested), 1, job)
                said = tested[0]
                self.assertIn("PR: ${{ steps.scope.outputs.pr }}", said)
                self.assertIn("RUN: ${{ steps.scope.outputs.run }}", said)
                run = said[said.index("run: |"):]
                self.assertEqual(
                    [ln.strip() for ln in run.splitlines()[1:] if ln.strip()],
                    ['echo "this exact tree passed tests.yml in pull request '
                     "#$PR's run $RUN (https://github.com/$GITHUB_REPOSITORY/"
                     'actions/runs/$RUN): the suite is not run again"'])

    def test_no_answer_runs_the_suite(self):
        # Gated on `!= 'no'` and `!= 'tested'`, never `== 'yes'`: a scope
        # that failed, said nothing or said anything else leaves the suite
        # on.
        self.assertNotRegex(self.wf, r"outputs\.code\s*==\s*'yes'")
        self.assertNotRegex(self.wf, r"outputs\.code\s*!=\s*'yes'")
        conditions = set(re.findall(r"\n\s+if: (.*steps\.scope\.outputs.*)",
                                    self.wf))
        self.assertEqual({"if: " + c for c in conditions},
                         {FULL_IF, CHANNELS_IF, TESTED_IF})
        # The scope's other answers are read by the step that says them.
        self.assertEqual(set(re.findall(r"steps\.scope\.outputs\.(\w+)", self.wf)),
                         {"code", "pr", "run"})

    def test_the_scope_step_alone_has_a_token(self):
        # GH_TOKEN (the job's own token) is in the env of the scope step of
        # the two suite jobs and nowhere else: no other step, no other job,
        # no job-level or workflow-level env, and no secret.
        code = "\n".join(ln for ln in self.wf.splitlines()
                         if not ln.lstrip().startswith("#"))
        self.assertEqual(code.count("github.token"), len(FAST_PATH_JOBS))
        self.assertEqual(code.count("GH_TOKEN"), len(FAST_PATH_JOBS))
        self.assertNotIn("GITHUB_TOKEN", code)
        self.assertNotIn("secrets.", code)
        self.assertNotRegex(code, r"\n(  |    )?env:")
        for job, block in self.jobs.items():
            steps = _steps(block)
            with self.subTest(job=job):
                holders = [n for n, step in enumerate(steps)
                           if "github.token" in step or "GH_TOKEN" in step]
                self.assertEqual(holders, [1] if job in FAST_PATH_JOBS else [])

    def test_the_suite_jobs_alone_may_read_pull_requests_and_runs(self):
        # The workflow's token reads the repository; the two suite jobs'
        # also reads pull requests and Actions runs (the scope's questions).
        top = self.wf[self.wf.index("\npermissions:\n"):self.wf.index("\njobs:\n")]
        self.assertEqual(re.findall(r"\n  ([a-z-]+): (\w+)", top),
                         [("contents", "read")])
        for job, block in self.jobs.items():
            with self.subTest(job=job):
                self.assertEqual(block.count("\n    permissions:\n"),
                                 1 if _job_permissions(block) else 0)
                if job in FAST_PATH_JOBS:
                    self.assertEqual(_job_permissions(block), SCOPE_PERMISSIONS)
                else:
                    self.assertIn(_job_permissions(block),
                                  ({}, {"contents": "read"}))
        self.assertNotRegex(self.wf, r":\s*write\b")

    def test_the_other_jobs_run_in_full(self):
        for job, block in self.jobs.items():
            if job in FAST_PATH_JOBS:
                continue
            with self.subTest(job=job):
                self.assertNotIn("steps.scope", block)
                self.assertNotIn("ci-scope.sh", block)
        kit = (REPO / ".github" / "workflows" / "kit-checks.yml").read_text()
        self.assertNotIn("scope", kit)

    def test_the_gates_job_has_the_tags_channels_json_names(self):
        # check-consistency.sh checks that every release channels.json
        # names is a tag only in a clone that has tags: a shallow checkout
        # had none, and the check never ran in CI.
        steps = _steps(self.jobs["gates"])
        self.assertIn("uses: actions/checkout@", steps[0])
        self.assertIn("fetch-depth: 0", steps[0])
        self.assertTrue(any("run: bash scripts/check-consistency.sh" in s
                            for s in steps))


class TestScopeStepRuns(_Sandbox):
    """The scope step's own `run:` block, run as the runner runs it (bash
    -e) in a made-up checkout whose two copies of scripts/ci-scope.sh say
    which one ran. The base commit's copy judges a change (a change cannot
    weaken the check it is judged by). When that copy cannot be read, a
    pull request gets no answer — its own copy never runs, the suite does
    — and any other event (a push, a manual run) this commit's copy."""

    BASES = 'echo "code=yes"\necho "copy=base $*"\n'
    OWN = 'echo "code=tested"\necho "pr=1"\necho "run=1"\necho "copy=own $*"\n'
    NONE = ("scope script: none (the base's cannot be read, and a pull request's own "
            "copy never judges it): no answer, the suite runs\n")
    LACKING = "a" * 40            # a commit the checkout does not have

    def setUp(self):
        super().setUp()
        jobs = _jobs((REPO / ".github" / "workflows" / "tests.yml").read_text())
        blocks = set()
        for job in FAST_PATH_JOBS:
            scope = _steps(jobs[job])[1]
            run = scope[scope.index("run: |\n") + len("run: |\n"):]
            blocks.add(textwrap.dedent(run).rstrip() + "\n")
        self.assertEqual(len(blocks), 1, "the two suite jobs run one block")
        self.block = blocks.pop()
        self.repo = self.d / "checkout"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.unscripted = self.commit({"README.md": "made up\n"})
        self.base = self.commit({"scripts/ci-scope.sh": self.BASES})
        self.commit({"scripts/ci-scope.sh": self.OWN, "src/code.py": "x = 2\n"})

    def commit(self, files):
        for name, body in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(body)
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "change")
        return self.git(self.repo, "rev-parse", "HEAD")

    def step(self, event, base):
        """The block run for `event` against `base`: its exit status, what
        it left in $GITHUB_OUTPUT, and its log."""
        temp = self.d / "runner-temp"
        temp.mkdir(exist_ok=True)
        output = self.d / "github-output"
        output.write_text("")
        r = subprocess.run(["bash", "-e", "-c", self.block], cwd=self.repo, text=True,
                           capture_output=True, timeout=60,
                           env=dict(self.env, RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(output),
                                    EVENT=event, BASE=base))
        return r.returncode, output.read_text(), r.stdout + r.stderr

    def test_the_base_commits_copy_judges(self):
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertEqual(self.step(event, self.base),
                                 (0, f"code=yes\ncopy=base {event} {self.base}\n",
                                  "scope script: the base commit's\n"))

    def test_a_pull_request_never_runs_its_own_copy(self):
        # A base the checkout lacks, a base with no script (the pull
        # request adds one), no base at all: no answer, so the suite runs
        # (its steps run unless the answer is `no` or `tested`), and the
        # pull request's own copy, which says `tested` here, did not run.
        for base in (self.LACKING, self.unscripted, ""):
            with self.subTest(base=base):
                self.assertEqual(self.step("pull_request", base), (0, "", self.NONE))

    def test_any_other_event_falls_back_to_this_commits_copy(self):
        log = "scope script: this commit's (the base's cannot be read)\n"
        for event, base in (("push", self.LACKING), ("push", self.unscripted),
                            ("workflow_dispatch", ""), ("schedule", "")):
            with self.subTest(event=event, base=base):
                self.assertEqual(self.step(event, base),
                                 (0, f"code=tested\npr=1\nrun=1\ncopy=own {event} {base}\n", log))

    def test_a_script_that_fails_leaves_what_it_said(self):
        # The step may fail (continue-on-error): with no `code=no` or
        # `code=tested` in its output, the suite runs.
        self.base = self.commit({"scripts/ci-scope.sh": "exit 3\n"})
        self.commit({"src/code.py": "x = 3\n"})
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertEqual(self.step(event, self.base),
                                 (3, "", "scope script: the base commit's\n"))


class TestGitleaks(unittest.TestCase):
    def test_no_word_list_allowlist(self):
        cfg = (REPO / ".gitleaks.toml").read_text()
        body = "\n".join(ln for ln in cfg.splitlines()
                         if not ln.lstrip().startswith("#"))
        self.assertIn("useDefault = true", body)
        self.assertNotIn("[[allowlists]]", body)
        self.assertNotRegex(body.lower(), r"fake|example|synthetic|dummy|"
                                          r"placeholder|made-?up")
        # An exception, if ever, is an exact value for one rule in one file.
        for rx in re.findall(r"regexes = \[(.*?)\]", body, re.S):
            for one in re.findall(r"'''(.*?)'''", rx):
                self.assertTrue(one.startswith("^") and one.endswith("$"), one)

    def test_ci_runs_the_regression_from_the_base(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        job = _jobs(wf)["secrets"]
        self.assertIn('git show "$BASE:.gitleaks.toml"', job)
        self.assertIn('git show "$BASE:scripts/gitleaks-regression.sh"', job)
        self.assertIn('bash "$reg" "$RUNNER_TEMP/gitleaks" '
                      '"$GITHUB_WORKSPACE/.gitleaks.toml"', job)
        for run in re.findall(r"run: \|\n(.*?)(?=\n      - |\Z)", job, re.S):
            self.assertNotIn("${{", run)          # event data only via env

    def _binary(self):
        b = os.environ.get("TAXJSON_GITLEAKS") or shutil.which("gitleaks")
        if not b:
            self.skipTest("no gitleaks binary (TAXJSON_GITLEAKS or PATH)")
        return b

    def test_regression_reports_ordinary_secrets(self):
        b = self._binary()
        reg = REPO / "scripts" / "gitleaks-regression.sh"
        r = subprocess.run(["bash", str(reg), b], capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # The old word-list config hides them: the regression says so.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "old.toml"
            cfg.write_text(
                "[extend]\nuseDefault = true\n[[allowlists]]\n"
                "regexTarget = \"match\"\nregexes = ['''(?i)fake|example|"
                "synthetic|placeholder|dummy|made-?up|0123456789|1234567890"
                "''', '''aB3dE5''']\n")
            r = subprocess.run(["bash", str(reg), b, str(cfg)],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not reported: scripts/fake-env.sh", r.stdout)

    def test_tracked_files_pass(self):
        b = self._binary()
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            # Tracked files only (a compiled __pycache__ holds the secret
            # shapes the tests assemble at run time).
            arc = subprocess.run(["git", "-C", str(REPO), "archive",
                                  "HEAD", "tests", "scripts", "src"],
                                 capture_output=True)
            if arc.returncode != 0:
                self.skipTest("not a git checkout")
            subprocess.run(["tar", "-x", "-C", td], input=arc.stdout,
                           check=True)
            r = subprocess.run([b, "dir", td, "--config",
                                str(REPO / ".gitleaks.toml"), "--redact",
                                "--no-banner", "--exit-code", "1"],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestReleaseWorkflow(unittest.TestCase):
    """release.yml: on the public repo only, a pushed vX.Y.Z tag gets its
    GitHub release from that tag's CHANGELOG section, scanned first."""

    def test_public_repo_tag_push_only(self):
        wf = (REPO / ".github" / "workflows" / "release.yml").read_text()
        on = wf[wf.index("\non:\n"):wf.index("\npermissions:")]
        self.assertEqual(on.strip(), 'on:\n  push:\n    tags: ["v*.*.*"]')
        jobs = _jobs(wf)
        self.assertEqual(list(jobs), ["release"])
        job = jobs["release"]
        self.assertIn("\n    if: github.repository == 'taxjson/taxjson'\n",
                      job)
        self.assertNotIn("secrets.", wf)
        notes = job.index('bash scripts/release-notes.sh "$TAG"')
        scan = job.index("bash scripts/check-pii.sh --message")
        create = job.index('gh release create "$TAG"')
        self.assertLess(notes, scan)
        self.assertLess(scan, create)
        self.assertIn("--verify-tag", job[create:])
        # The release's text is the scanned notes, cut when GitHub would
        # refuse them (backlog TJ-6400): made after the scan, from its file.
        body = job.index('bash scripts/release-body.sh "$TAG" "$RUNNER_TEMP/notes.md" > "$RUNNER_TEMP/body.md"')
        self.assertLess(scan, body)
        self.assertLess(body, create)
        self.assertIn('-F "$RUNNER_TEMP/body.md"', job[create:])
        self.assertNotIn('-F "$RUNNER_TEMP/notes.md"', job)

    def test_release_body_script(self):
        # Backlog TJ-6400: GitHub refuses a release text of more than 125,000
        # characters; v5.0.0's notes had 294,396 and its release was not made.
        script = str(REPO / "scripts" / "release-body.sh")
        with __import__("tempfile").TemporaryDirectory() as d:
            notes = Path(d) / "notes.md"
            env = {"PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"}

            def run(text, *more, tag="v1.2.3", **extra):
                notes.write_bytes(text.encode())
                return subprocess.run(["bash", script, tag, str(notes), *more], capture_output=True,
                                      env={**env, **extra})

            # Notes GitHub takes: as they are, byte for byte.
            short = "### Fixed\n\n- One.\n- Two: caf\u00e9.\n"
            r = run(short)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, short.encode(), b""))
            # Longer ones: their start, in whole lines, then where the rest is.
            entries = [f"- Entry {n}: " + "made-up words " * 70 for n in range(400)]
            long = "### Fixed\n\n" + "\n".join(entries) + "\n"
            self.assertGreater(len(long), 125000)
            r = run(long)
            out = r.stdout.decode()
            self.assertEqual((r.returncode, r.stderr), (0, b""))
            self.assertLessEqual(len(r.stdout), 120000)
            self.assertGreater(len(r.stdout), 118000)
            rest = ("These notes are cut here: GitHub takes 125,000 characters for a release, and v1.2.3's "
                    "notes are longer. All of them are the `## v1.2.3` section of CHANGELOG.md.\n")
            self.assertTrue(out.endswith("\n\n" + rest), out[-300:])
            kept = out[:-len(rest) - 1]
            self.assertTrue(long.startswith(kept))
            self.assertTrue(kept.endswith("made-up words \n"))               # a whole entry, not a part of one
            # On GitHub Actions the CHANGELOG is a link to the file at the tag.
            r = run(long, GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="taxjson/taxjson")
            self.assertTrue(r.stdout.decode().endswith(
                "the `## v1.2.3` section of [CHANGELOG.md](https://github.com/taxjson/taxjson/blob/v1.2.3/"
                "CHANGELOG.md).\n"))
            # Bytes are counted, so characters of more than one byte still fit, whole.
            r = run("".join(f"- {n} " + "\u00e9" * 500 + "\n" for n in range(300)))
            self.assertLessEqual(len(r.stdout), 120000)
            self.assertLessEqual(len(r.stdout.decode()), 125000)
            # Never cut inside a ``` block, and no heading left with nothing under it.
            fenced = ("- Before.\n\n### Changed\n\n```\n" + "code\n" * 100 + "```\n\n- After.\n"
                      + "- More. " * 200 + "\n")
            r = run(fenced, "400")
            out = r.stdout.decode()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(out.startswith("- Before.\n\nThese notes are cut here"), out)
            self.assertNotIn("```", out)
            self.assertNotIn("### Changed", out)
            r = run(fenced, "1000")                                           # the block fits: kept whole
            out = r.stdout.decode()
            self.assertEqual(out.count("```"), 2)
            self.assertIn("```\n\n- After.\n\nThese notes are cut here", out)
            # A first line longer than the room: the paragraph alone.
            r = run("- " + "x" * 5000 + "\n- Two.\n", "1000")
            self.assertTrue(r.stdout.decode().startswith("These notes are cut here"), r.stdout[:80])
            self.assertEqual(r.stdout.count(b"\n"), 1)
            # What it refuses, before anything is printed.
            for args, why in ((("v1.2.3", str(Path(d) / "none.md")), "cannot read"),
                              (("v1.2", str(notes)), "not a release tag"),
                              (("v1.2.3](x)", str(notes)), "not a release tag"),
                              (("v1.2.3", str(notes), "many"), "whole number"), (("v1.2.3",), "usage:")):
                r = subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env)
                self.assertEqual((r.returncode, r.stdout), (2, ""), args)
                self.assertIn(why, r.stderr)

    def test_release_notes_script(self):
        with __import__("tempfile").TemporaryDirectory() as d:
            cl = Path(d) / "CHANGELOG.md"
            cl.write_text("# Changelog\n\n## Unreleased\n\n## v1.2.3 (2026-01-02)"
                          "\n\n- One.\n- Two.\n\n## v1.2.30 (2026-01-01)\n\n"
                          "- Not this.\n")
            run = lambda tag: subprocess.run(  # noqa: E731
                ["bash", str(REPO / "scripts" / "release-notes.sh"), tag,
                 str(cl)], capture_output=True, text=True).stdout
            self.assertEqual(run("v1.2.3"), "- One.\n- Two.\n")
            self.assertEqual(run("v1.2.30"), "- Not this.\n")
            self.assertEqual(run("v9.9.9"), "")
            # A cancelled version's section (scripts/release.sh --cancel,
            # above the newest release) is no release's notes (backlog TJ-5830).
            cl.write_text(cl.read_text().replace(
                "## Unreleased\n", "## Unreleased\n\n- Given back.\n\n## v1.2.4 (cancelled)\n\n"
                "Not released: what it held is in the next release.\n", 1))
            self.assertEqual(run("v1.2.4"), "")
            self.assertEqual(run("v1.2.3"), "- One.\n- Two.\n")


class TestPrivacyWatch(unittest.TestCase):
    def test_runs_daily_on_the_public_repo_only(self):
        wf = (REPO / ".github" / "workflows" / "privacy-watch.yml").read_text()
        self.assertIn("\n    if: github.event_name != 'schedule' || "
                      "github.repository == 'taxjson/taxjson'\n", wf)
        self.assertIn("TAXJSON_SLUG: taxjson/taxjson\n", wf)

    def test_workflow_is_daily_read_only_and_secret_free(self):
        wf = (REPO / ".github" / "workflows" / "privacy-watch.yml").read_text()
        self.assertRegex(wf, r"\n  schedule:\n    - cron: \"[^\"]+\"")
        self.assertIn("\n  workflow_dispatch:\n", wf)
        perms = wf[wf.index("\npermissions:\n"):wf.index("\njobs:")]
        self.assertEqual(sorted(re.findall(r"\n  ([a-z-]+): (\w+)", perms)),
                         [("contents", "read"), ("issues", "read"),
                          ("pull-requests", "read")])
        self.assertNotIn("secrets.", wf)
        self.assertIn("GH_TOKEN: ${{ github.token }}", wf)
        self.assertIn("run: bash scripts/check-public.sh --days 2", wf)


class TestCheckPublicDays(_Sandbox):
    """check-public.sh --days N: what changed lately, plus main's recent
    commit messages (scanned as messages)."""

    def setUp(self):
        super().setUp()
        self.env["TAXJSON_SLUG"] = "taxjson/taxjson"

    def run_check(self, *args, commits=(), **public):
        table = _public_api(**public)
        table["repos/taxjson/taxjson/commits?"] = list(commits)
        f = self.d / "api.json"
        f.write_text(json.dumps(table))
        self.env["GH_STUB_API"] = str(f)
        return subprocess.run(["bash", str(REPO / "scripts" /
                                           "check-public.sh"), *args],
                              capture_output=True, text=True, env=self.env)

    def test_recent_items_and_commit_messages(self):
        amount = "7" + ",654.32"
        r = self.run_check(
            "--days", "2",
            commits=[{"sha": "a" * 40, "commit": {"message": "Fix a typo"}},
                     {"sha": "b" * 40,
                      "commit": {"message": f"Totals now {amount}"}}],
            commit_comments=[{"html_url": "https://x/c/1", "body": "old",
                              "updated_at": "2000-01-01T00:00:00Z"}])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("!! commits of taxjson/taxjson:", r.stdout)
        self.assertIn("in commit bbbbbbbbbbbb:", r.stdout)
        self.assertNotIn("commit aaaaaaaaaaaa", r.stdout)
        self.assertNotIn(amount, r.stdout + r.stderr)
        paths = [c[2] for c in self.gh_calls() if c[0] == "api"]
        since = [p for p in paths if "since=" in p]
        self.assertEqual(sorted(p.split("?")[0].rsplit("/", 1)[-1]
                                for p in since),
                         ["comments", "comments", "commits", "issues"])
        self.assertTrue(any(p.startswith("repos/taxjson/taxjson/releases?")
                            and "since" not in p for p in paths))
        r = self.run_check("--days", "2", commits=[
            {"sha": "a" * 40, "commit": {"message": "Fix a typo"}}],
            commit_comments=[{"html_url": "https://x/c/1", "body": "old",
                              "updated_at": "2000-01-01T00:00:00Z"}])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1 commits", r.stdout)
        self.assertIn("0 commit-comments", r.stdout)   # older than --days

    def test_without_days_no_commits_and_bad_days(self):
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("commits,", r.stdout + ",")
        self.assertFalse([c for c in self.gh_calls()
                          if c[0] == "api" and "/commits?" in c[2]])
        r = self.run_check("--days", "soon")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--days takes a whole number", r.stderr)

    def test_a_token_needs_no_login(self):
        self.env["GH_STUB_AUTH"] = "fail"
        self.assertEqual(self.run_check().returncode, 2)
        self.env["GH_TOKEN"] = "stub"
        r = self.run_check("--days", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestLand(_LandRepo):
    def test_without_required_checks_it_waits_and_merges_itself(self):
        self.set_state()
        mine = self.commit()
        r = self.land()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("merging it (rebase) here once every check has passed",
                      r.stdout)
        self.assertFalse([c for c in self.calls("pr", "merge")
                          if "--auto" in c])
        landed = self.origin_main()
        self.assertNotEqual(landed, mine, "a rebase merge: a new id")
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"), landed)
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s"),
                         "a change")
        self.assertEqual(self.origin_branches(), ["refs/heads/main"])
        create = self.calls("pr", "create")[0]
        self.assertEqual(create[create.index("--base") + 1], "main")
        self.assertEqual(create[create.index("--title") + 1], "a change")
        self.assertIn(f"✓ landed 1 commit(s) on main as {landed[:9]}",
                      r.stdout)

    def test_required_checks_use_auto_merge(self):
        self.set_state(rules=True, strict=True, auto_ok=True)
        self.commit("one")
        self.commit("two")
        r = self.land()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("GitHub merges it (rebase) once its required checks "
                      "pass", r.stdout)
        auto = [c for c in self.calls("pr", "merge") if "--auto" in c]
        self.assertEqual(len(auto), 1)
        self.assertIn("--rebase", auto[0])
        create = self.calls("pr", "create")[0]
        self.assertEqual(create[create.index("--title") + 1], "one (+1 more)")
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"),
                         self.origin_main())

    def test_an_earlier_pull_requests_checks_are_not_this_ones(self):
        # The same commit landed again: GitHub still shows the failed check
        # of the last pull request's run; only this branch's run counts.
        self.set_state(stale=True, runs="2")
        self.commit()
        r = self.land()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"),
                         self.origin_main())
        create = self.calls("pr", "create")[0]
        branch = create[create.index("--head") + 1]
        runs = [c for c in self.calls("api") if "/actions/runs?" in c[1]]
        self.assertTrue(runs and all(f"branch={branch}&" in c[1] for c in runs), runs)
        self.assertFalse(self.calls("pr", "checks"))

    def test_a_failed_check_closes_the_pull_request(self):
        self.set_state(rules=True, strict=True, auto_ok=True, checks="fail")
        mine = self.commit()
        start = self.origin_main()
        r = self.land()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Check(s) failed: ruff (critical tier), pii / new "
                      "commits", r.stderr)
        self.assertIn("the pull request is closed", r.stderr)
        # Auto-merge is turned on only once every check passed (backlog
        # TJ-0942): never here, so nothing to turn off.
        self.assertFalse([c for c in self.calls("pr", "merge")
                          if "--auto" in c or "--disable-auto" in c])
        close = self.calls("pr", "close")
        self.assertEqual(len(close), 1)
        self.assertIn("--delete-branch", close[0])
        self.assertEqual(self.origin_main(), start)
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"), mine)

    def test_timeout_leaves_it_open(self):
        self.set_state(checks="pending")
        self.commit()
        r = self.land("--timeout", "0")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("merge it (gh pr merge https://github.com/taxjson/"
                      "taxjson/pull/7 --rebase --delete-branch)", r.stderr)
        self.assertFalse(self.calls("pr", "close"))

    def test_a_pull_request_workflow_with_no_run_yet_is_pending(self):
        # kit-checks.yml beside tests.yml: a poll that sees only the runs
        # GitHub has created so far (the stub answers with the CI run
        # alone) must not call the other workflow passed and merge.
        self.workflow("CI")
        self.workflow("kit-checks")
        self.workflow("nightly", pull_request=False)   # not a check of a pull request
        self.workflow("watch", paths=True)             # of a few pull requests only
        self.git(self.dev, "add", "-A")
        self.set_state()
        self.commit("with workflows")
        start = self.origin_main()
        r = self.land("--timeout", "0")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(self.origin_main(), start)
        self.assertFalse(self.calls("pr", "close"))
        # Every pull-request workflow has its run: it merges.
        (self.dev / ".github" / "workflows" / "kit-checks.yml").unlink()
        self.git(self.dev, "add", "-A")
        self.set_state()
        self.commit("one workflow")
        r = self.land("--timeout", "0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"),
                         self.origin_main())

    def test_refusals_push_nothing(self):
        self.set_state()
        r = self.land()
        self.assertEqual(r.returncode, 0)
        self.assertIn("Nothing to land", r.stdout)
        # The PII gate refuses: nothing pushed, no pull request.
        hook = self.dev / "scripts" / "hooks" / "pre-push"
        hook.write_text("echo 'stub gate ran' >&2\nexit 1\n")
        hook.chmod(0o644)
        self.commit()
        r = self.land()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("stub gate ran", r.stderr)
        self.assertIn("pre-push gate refused — nothing pushed", r.stderr)
        self.assertEqual(self.origin_branches(), ["refs/heads/main"])
        self.assertFalse(self.calls("pr"))
        # Behind origin/main.
        other = self.d / "other"
        self.git(self.d, "clone", "-q", str(self.origin), str(other))
        (other / "g.txt").write_text("x\n")
        self.git(other, "add", "g.txt")
        self.git(other, "commit", "-q", "-m", "elsewhere")
        self.git(other, "push", "-q", "origin", "main")
        r = self.land()
        self.assertEqual(r.returncode, 2)
        self.assertIn("main moved on by 1 commit(s)", r.stderr)
        # Off main.
        self.git(self.dev, "checkout", "-q", "-b", "side")
        r = self.land()
        self.assertEqual(r.returncode, 2)
        self.assertIn("Land from main", r.stderr)

    def test_direct_escape_hatch(self):
        self.set_state()
        mine = self.commit()
        r = self.land(TAXJSON_LAND_DIRECT="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("direct push, TAXJSON_LAND_DIRECT=1", r.stdout)
        self.assertEqual(self.origin_main(), mine)
        self.assertFalse(self.calls("pr"))

    def test_never_no_verify(self):
        for f in ("land.sh", "release.sh", "promote.sh"):
            text = (REPO / "scripts" / f).read_text()
            code = "\n".join(ln for ln in text.splitlines()
                             if not ln.lstrip().startswith("#"))
            self.assertNotIn("--no-verify", code, f)


if __name__ == "__main__":
    unittest.main()
