"""scripts/ci-scope.sh: CI's two fast paths, a change to channels.json alone
and a push whose tree a merged pull request's run already tested.

The suite jobs of .github/workflows/tests.yml (test, test-extras) skip the
suite only when the script says `code=no` or `code=tested`.

`code=no`: a pull request or a push whose one change against a known base
is channels.json, modified in place. Every other case — another file, a
rename to or from it, an added or deleted file, a mode change, no usable
base, a schedule or a manual run — is `code=yes`, the full run.

`code=tested` (TestTestedByItsPullRequest): a push, never a pull request,
of more than channels.json, when GitHub names one merged pull request with
HEAD as its merge commit, that pull request's head commit has HEAD's tree
and holds the push's `before`, and every tests.yml run of a pull request on
that head passed. Any doubt — no such pull request or two, another tree, a
base the head does not hold, a run that failed, was cancelled or is still
going, a run listed twice or of another workflow, no gh, a gh that fails or
answers with something else, a fetch that fails, no token — is `code=yes`.
What git or gh said of a failure is in the log, each line behind
`ci-scope: git: ` or `ci-scope: gh: `.

The workflow's shape (no job-level skip, the scope step first, every later
step gated, the token and the permissions) is checked in
features.repo_checks.test_release_and_ci_hardening.

Every repository here is made up in a temporary folder; a remote is a local
bare repository or a path that does not exist, and `gh` is a stand-in on
PATH that answers from files: nothing reaches the network.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _paths

REPO = _paths.REPO
SCOPE = REPO / "scripts" / "ci-scope.sh"
_GIT_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
             "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")
# What would let the script ask the real GitHub: never from a test.
_GITHUB_VARS = tuple("GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GH_HOST GH_REPO "
                     "GITHUB_REPOSITORY".split())
CHANNELS = '{\n  "stable": "v1.2.3",\n  "beta": "v1.2.3"\n}\n'
PROMOTED = '{\n  "stable": "v1.2.4",\n  "beta": "v1.2.4"\n}\n'
SAID = ("only channels.json changed against {base}: the suite ran on {base} "
        "(its pull request's run or its push run); here only the channels "
        "tests run")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"),
                     "git and bash required")
class _ScopeRepo(unittest.TestCase):
    """A made-up repository in a temporary folder, and the script run in it
    with no way to GitHub (no token, no repository named)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Path(folder.name)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                        GIT_AUTHOR_NAME="Synthetic", GIT_AUTHOR_EMAIL="test@example.com",
                        GIT_COMMITTER_NAME="Synthetic",
                        GIT_COMMITTER_EMAIL="test@example.com")
        for key in _GIT_VARS + _GITHUB_VARS:
            self.env.pop(key, None)
        self.repo = self.d / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        # A remote that is not there: a base the clone lacks cannot be fetched.
        self.git("remote", "add", "origin", str(self.d / "no-such-remote.git"))

    def git(self, *args, cwd=None):
        r = subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env,
                           text=True, capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def commit(self, files=None, remove=(), message="change"):
        """Write `files` ({name: text}), delete `remove`, commit; the id."""
        for name, text in (files or {}).items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        for name in remove:
            (self.repo / name).unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def base(self, **extra):
        files = {"channels.json": CHANNELS, "src/code.py": "x = 1\n"}
        files.update(extra)
        return self.commit(files, message="base")

    def scope(self, event, base, cwd=None, env=None):
        r = subprocess.run([shutil.which("bash"), str(SCOPE), event, base],
                           cwd=cwd or self.repo, env=env or self.env, text=True,
                           capture_output=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # One decision, and nothing else, for $GITHUB_OUTPUT.
        self.assertRegex(r.stdout, r"\A(code=(yes|no)|code=tested\npr=[0-9]+\nrun=[0-9]+)\n\Z",
                         r.stderr)
        # Every line of the log is the script's own, or an entry of its
        # list of changes: none can start as another program wrote it (a
        # line that starts with `::` is a command to the Actions runner).
        for line in r.stderr.splitlines():
            self.assertRegex(line, r"\A(ci-scope: |  \S)", r.stderr)
        return r.stdout.strip(), r.stderr

    def assertFull(self, event, base, why, cwd=None, env=None):
        code, log = self.scope(event, base, cwd=cwd, env=env)
        self.assertEqual(code, "code=yes", log)
        self.assertIn(why, log)
        self.assertIn("— the full run", log)
        self.assertNotIn("only channels.json changed", log)
        self.assertNotIn("the suite is not run again", log)
        return log


class TestCiScope(_ScopeRepo):
    # ------------------------------------------------------ channels only
    def test_exactly_channels_json_is_channels_only(self):
        base = self.base()
        self.commit({"channels.json": PROMOTED}, message="Promote v1.2.4")
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                code, log = self.scope(event, base)
                self.assertEqual(code, "code=no", log)
                self.assertIn(SAID.format(base=base), log)
                self.assertIn(f"changed against {base}:", log)
                self.assertIn("  M channels.json (100644 -> 100644)", log)

    def test_several_commits_that_change_only_channels_json(self):
        # A push that brings two promotes: the diff against `before` is
        # still channels.json alone.
        base = self.base()
        self.commit({"channels.json": PROMOTED.replace("v1.2.4\"\n", "v1.2.3\"\n")})
        self.commit({"channels.json": PROMOTED})
        code, log = self.scope("push", base)
        self.assertEqual(code, "code=no", log)

    def test_a_shallow_checkout_fetches_its_base(self):
        base = self.base()
        self.commit({"channels.json": PROMOTED})
        origin = self.d / "origin.git"
        self.git("clone", "-q", "--bare", str(self.repo), str(origin), cwd=self.d)
        shallow = self.d / "shallow"
        self.git("clone", "-q", "--depth=1", origin.as_uri(), str(shallow), cwd=self.d)
        r = subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=shallow,
                           env=self.env, capture_output=True)
        self.assertNotEqual(r.returncode, 0, "the base is not in the shallow clone")
        code, log = self.scope("pull_request", base, cwd=shallow)
        self.assertEqual(code, "code=no", log)

    # ------------------------------------------------------ the full run
    def test_channels_json_and_any_other_file_is_the_full_run(self):
        for other in ({"src/code.py": "x = 2\n"}, {"README.md": "new\n"},
                      {"docs/new.md": "a new file\n"}):
            with self.subTest(other=other):
                base = self.base()
                self.commit({"channels.json": PROMOTED, **other})
                log = self.assertFull("pull_request", base,
                                      "more (or other) than channels.json changed")
                self.assertIn("M channels.json", log)
                self.assertIn(next(iter(other)), log)

    def test_another_file_alone_is_the_full_run(self):
        base = self.base()
        self.commit({"src/code.py": "x = 2\n"})
        self.assertFull("push", base, "more (or other) than channels.json changed")

    def test_a_rename_from_channels_json_is_the_full_run(self):
        base = self.base()
        self.git("mv", "channels.json", "channels.old.json")
        self.commit()
        log = self.assertFull("pull_request", base, "more (or other)")
        self.assertIn("D channels.json", log)
        self.assertIn("A channels.old.json", log)

    def test_a_rename_to_channels_json_is_the_full_run(self):
        # The base has no channels.json: a rename detector would show
        # channels.json alone.
        base = self.commit({"next.json": CHANNELS, "src/code.py": "x = 1\n"})
        self.git("mv", "next.json", "channels.json")
        self.commit({"channels.json": PROMOTED})
        log = self.assertFull("pull_request", base, "more (or other)")
        self.assertIn("A channels.json", log)
        self.assertIn("D next.json", log)

    def test_added_or_deleted_channels_json_is_the_full_run(self):
        base = self.commit({"src/code.py": "x = 1\n"})
        self.commit({"channels.json": CHANNELS})
        log = self.assertFull("pull_request", base, "more (or other)")
        self.assertIn("A channels.json", log)
        base = self.git("rev-parse", "HEAD")
        self.commit(remove=["channels.json"])
        log = self.assertFull("push", base, "more (or other)")
        self.assertIn("D channels.json", log)

    def test_a_mode_change_is_the_full_run(self):
        base = self.base()
        (self.repo / "channels.json").write_text(PROMOTED)
        self.git("add", "channels.json")
        self.git("update-index", "--chmod=+x", "channels.json")
        self.git("commit", "-q", "-m", "executable")
        log = self.assertFull("pull_request", base, "more (or other)")
        self.assertIn("(100644 -> 100755)", log)
        base = self.git("rev-parse", "HEAD")      # the mode alone, back
        self.git("update-index", "--chmod=-x", "channels.json")
        self.git("commit", "-q", "-m", "not executable")
        self.assertFull("push", base, "more (or other)")

    def test_nothing_changed_is_the_full_run(self):
        base = self.base()
        self.assertFull("pull_request", base, "more (or other)")

    def test_no_usable_base_is_the_full_run(self):
        self.base()
        self.commit({"channels.json": PROMOTED})
        for base, why in (("", "no base commit is known ('none')"),
                          ("0" * 40, "the base is all zeros"),
                          ("main", "no base commit is known ('main')"),
                          ("HEAD~1", "no base commit is known"),
                          ("a" * 39, "no base commit is known"),
                          # (one line of the log, whatever the base holds)
                          ("ab" * 20 + "\n", f"no base commit is known ('{'ab' * 20} ')"),
                          ("ab" * 20 + "\n::" + "error::made up", "no base commit is known"),
                          ("d" * 40, "is not in this checkout and could not be fetched")):
            with self.subTest(base=base):
                log = self.assertFull("push", base, why)
        # Why the fetch failed: git's own words, each line behind a prefix.
        self.assertIn(f"ci-scope: git fetch --depth=1 origin {'d' * 40} failed (exit 128)", log)
        self.assertRegex(log, r"(?m)^ci-scope: git: fatal: .*no-such-remote\.git")

    def test_events_but_pull_request_and_push_are_the_full_run(self):
        base = self.base()
        self.commit({"channels.json": PROMOTED})
        for event in ("schedule", "workflow_dispatch", "pull_request_target",
                      "merge_group", ""):
            with self.subTest(event=event):
                self.assertFull(event, base, "not a pull request or a push")

    def test_no_head_is_the_full_run(self):
        # An empty repository: no HEAD commit to compare.
        self.assertFull("push", "e" * 40, "there is no HEAD commit")

    # ------------------------------------------------------ the tests it names
    def test_the_channels_tests_it_names_exist(self):
        r = subprocess.run(["bash", str(SCOPE), "--tests"], env=self.env, text=True,
                           capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        ids = r.stdout.split()
        self.assertTrue(ids)
        names = set()
        for test_id in ids:
            parts = test_id.split(".")
            for n in range(len(parts), 0, -1):
                module = _paths.TESTS.joinpath(*parts[:n]).with_suffix(".py")
                if module.is_file():
                    break
            else:
                self.fail(f"no test module for {test_id}")
            names.add(parts[n - 1])
            text = module.read_text(encoding="utf-8")
            rest = parts[n:]
            if rest:
                self.assertRegex(text, rf"(?m)^class {re.escape(rest[0])}\(", test_id)
            if len(rest) > 1:
                self.assertRegex(text, rf"(?m)^    def {re.escape(rest[1])}\(", test_id)
        # The test that reads the checkout's own channels.json is among them.
        self.assertIn("features.install.test_release_channels.TestParseChannels", ids)
        self.assertIn("test_consistency_release_tags", names)


# gh stand-in for scripts/ci-scope.sh: every call is logged to $GH_STUB_LOG
# (its arguments, a JSON line each), and `pr list` and `run list` answer
# with the text of $GH_STUB_DIR/pr.json and run.json as they are (no
# filter of its own: the script must not trust one). A file pr.fail or
# run.fail makes that call fail as gh does on an HTTP error, saying the
# file's text on stderr (empty: gh's usual line); a file pr.warn or
# run.warn is said on stderr by a call that answers; any other command
# exits 2.
_SCOPE_GH = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_STUB_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if args[:2] not in (["pr", "list"], ["run", "list"]):
    sys.exit(2)
there = os.path.join(os.environ["GH_STUB_DIR"], args[0])
if os.path.exists(there + ".fail"):
    sys.stderr.write(open(there + ".fail", newline="").read() or "gh: Server Error (HTTP 502)\n")
    sys.exit(1)
if os.path.exists(there + ".warn"):
    sys.stderr.write(open(there + ".warn", newline="").read())
sys.stdout.write(open(there + ".json").read())
"""
_OTHER = "c" * 40             # a commit of another pull request


class TestTestedByItsPullRequest(_ScopeRepo):
    """A landing as GitHub makes it (scripts/land.sh): the commits of a
    branch, kept by origin as refs/pull/7/head, rebase-merged onto main
    with new ids; CI's checkout is a clone of main two commits deep, which
    has neither the branch nor (past one commit) the push's `before`. gh
    names the pull request and its run."""

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.ci = self.d / "ci"
        self.answers = self.d / "gh"
        self.answers.mkdir()
        self.log = self.d / "gh.log"
        tools = self.d / "bin"
        tools.mkdir()
        gh = tools / "gh"
        gh.write_text(_SCOPE_GH)
        gh.chmod(0o755)
        self.asking = dict(self.env, PATH=f"{tools}{os.pathsep}{self.env['PATH']}",
                           GH_TOKEN="stub", GITHUB_REPOSITORY="owner/dev",
                           GH_STUB_DIR=str(self.answers), GH_STUB_LOG=str(self.log))

    # ------------------------------------------------------ the fixture
    def land(self, commits=({"src/code.py": "x = 2\n"},), moved=None, depth=2):
        """Main with a base; a branch of `commits` on it; `moved` ({name:
        text}), when given, lands on main meanwhile; the rebase merge; the
        checkout, `depth` commits deep (None: whole). Sets before (the
        push's `before`), head (the pull request's head commit) and merged
        (main's new tip), and gh's answers for a landing that passed."""
        self.base(**{"other.txt": "1\n"})
        self.git("checkout", "-q", "-b", "land")
        for n, files in enumerate(commits):
            self.commit(files, message=f"change {n + 1}")
        self.head = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        if moved:
            self.commit(moved, message="landed meanwhile")
        self.before = self.git("rev-parse", "HEAD")
        # GitHub's rebase merge: the same patches, GitHub the committer.
        github = dict(self.env, GIT_COMMITTER_NAME="GitHub",
                      GIT_COMMITTER_DATE="2030-01-01T00:00:00Z")
        r = subprocess.run(["git", "cherry-pick", "main..land"], cwd=self.repo, env=github,
                           text=True, capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.merged = self.git("rev-parse", "HEAD")
        self.assertNotIn(self.merged, (self.head, self.before))
        self.git("clone", "-q", "--bare", str(self.repo), str(self.origin), cwd=self.d)
        self.git("update-ref", "refs/pull/7/head", self.head, cwd=self.origin)
        self.git("update-ref", "-d", "refs/heads/land", cwd=self.origin)
        how = [] if depth is None else [f"--depth={depth}"]
        self.git("clone", "-q", *how, self.origin.as_uri(), str(self.ci), cwd=self.d)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.ci), self.merged)
        self.assertFalse(self.has(self.head), "the checkout has main alone")
        self.answer(pr=[self.pull(7), self.pull(6, head=_OTHER, merged="d" * 40),
                        self.pull(5, head="e" * 40, merged=None)],
                    run=[self.ran()])

    def has(self, commit):
        return subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=self.ci,
                              env=self.env, capture_output=True).returncode == 0

    def tree(self, commit, cwd=None):
        return self.git("rev-parse", f"{commit}^{{tree}}", cwd=cwd or self.repo)

    def pull(self, number, head=None, merged=""):
        """A `gh pr list` entry (merged=None: no merge commit)."""
        return {"number": number, "headRefOid": head or self.head,
                "mergeCommit": None if merged is None else {"oid": merged or self.merged}}

    def ran(self, ident=4242, status="completed", conclusion="success", head=None,
            event="pull_request", workflow="tests"):
        """A `gh run list` entry."""
        return {"databaseId": ident, "status": status, "conclusion": conclusion,
                "headSha": head or self.head, "event": event, "workflowName": workflow}

    def answer(self, pr=None, run=None):
        """What gh says: a list (as JSON), or text as it is."""
        for name, value in (("pr", pr), ("run", run)):
            if value is not None:
                text = value if isinstance(value, str) else json.dumps(value)
                (self.answers / f"{name}.json").write_text(text)

    def asked(self):
        """gh's calls so far (each its arguments), then forgotten."""
        if not self.log.exists():
            return []
        calls = [json.loads(ln) for ln in self.log.read_text().splitlines()]
        self.log.unlink()
        return calls

    def push(self, env=None):
        return self.scope("push", self.before, cwd=self.ci, env=env or self.asking)

    def assertTested(self, run="4242"):
        code, log = self.push()
        self.assertEqual(code, f"code=tested\npr=7\nrun={run}", log)
        self.assertIn(f"this exact tree passed tests.yml in pull request #7's run {run}: "
                      "the suite is not run again", log)
        self.assertNotIn("— the full run", log)
        return log

    def assertNotTested(self, why, env=None):
        log = self.assertFull("push", self.before, why, cwd=self.ci, env=env or self.asking)
        self.assertIn("more (or other) than channels.json changed, and no pull request's "
                      "run is known to have tested this tree — the full run", log)
        return log

    # ------------------------------------------------------ tested
    def test_a_landing_is_tested_by_its_pull_request(self):
        self.land()
        log = self.assertTested()
        # What it saw: the pull request, the commits, the trees, the run.
        tree = self.tree(self.merged)
        self.assertEqual(tree, self.tree(self.head))
        for said in (f"pull request #7 was merged as HEAD ({self.merged}); its head is "
                     f"{self.head}",
                     f"trees: HEAD {self.merged} has {tree}, the pull request's head "
                     f"{self.head} has {tree}",
                     f"the push's base {self.before} is an ancestor of that head",
                     "tests.yml passed on that head for the pull request: run 4242"):
            self.assertIn(said, log)
        self.assertNotIn("a shallow checkout: looking", log)    # its parent is the base
        # The two questions, as asked: by repository, never by a search.
        self.assertEqual(self.asked(), [
            ["pr", "list", "--repo", "owner/dev", "--base", "main", "--state", "merged",
             "--limit", "20", "--json", "number,headRefOid,mergeCommit"],
            ["run", "list", "--repo", "owner/dev", "--workflow", "tests.yml",
             "--commit", self.head, "--event", "pull_request",
             "--json", "conclusion,status,databaseId,headSha,event,workflowName"]])

    LOOKING = "a shallow checkout: looking {} commits back from the pull request's head"

    def several(self, count, looked):
        # The checkout (two commits deep) has neither the push's `before`
        # nor the commits between it and the pull request's head: both are
        # fetched, the history deepened until the base is seen.
        self.land(commits=[{"src/code.py": f"x = {n}\n"} for n in range(2, count + 2)])
        self.assertFalse(self.has(self.before))
        log = self.assertTested()
        self.assertTrue(self.has(self.head) and self.has(self.before))
        self.assertEqual([depth for depth in (11, 101) if self.LOOKING.format(depth) in log],
                         looked)

    def test_a_landing_of_several_commits(self):
        self.several(3, looked=[11])

    def test_a_landing_of_more_commits_than_the_first_deepening(self):
        self.several(12, looked=[11, 101])

    def test_a_whole_clone_stays_whole(self):
        # --depth is for a shallow clone alone: it would cut a whole one
        # (and here, deepened past the first commit, make it whole again).
        self.land(commits=[{"src/code.py": "x = 2\n"}, {"src/code.py": "x = 3\n"}], depth=None)
        log = self.assertTested()
        self.assertNotIn("a shallow checkout", log)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository", cwd=self.ci), "false")
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.ci), "3")

    def test_every_run_passed_names_the_newest(self):
        self.land()
        self.answer(run=[self.ran(4242), self.ran(4250), self.ran(4199)])
        log = self.assertTested(run="4250")
        self.assertIn("for the pull request: run 4250 4242 4199", log)

    # ------------------------------------------------------ never tested
    def test_a_pull_request_is_never_tested(self):
        # The same checkout and the same answers: only a push asks.
        self.land()
        self.assertFull("pull_request", self.before, "more (or other) than channels.json changed",
                        cwd=self.ci, env=self.asking)
        self.assertEqual(self.asked(), [])
        self.assertTested()

    def test_a_tree_that_differs_is_the_full_run(self):
        # Main moved before the merge: what landed holds that change too.
        self.land(moved={"other.txt": "2\n"})
        self.assertNotEqual(self.tree(self.merged), self.tree(self.head))
        log = self.assertNotTested("the trees differ: what landed is not what the pull "
                                   "request's run tested")
        self.assertIn(f"HEAD {self.merged} has {self.tree(self.merged)}", log)
        self.assertIn(f"head {self.head} has {self.tree(self.head)}", log)
        self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])

    def test_another_tree_on_the_same_base_is_the_full_run(self):
        # The head GitHub names is not what landed: an older head of the
        # pull request (pushed over since), built on the push's `before`,
        # kept by origin, with another tree, and its run passed. The base
        # check holds here, so the tree check alone refuses it — before
        # GitHub is asked about any run.
        self.land()
        self.git("checkout", "-q", "-b", "older", self.before)
        older = self.commit({"src/code.py": "x = 99\n"}, message="an older head")
        self.git("checkout", "-q", "main")
        self.git("fetch", "-q", str(self.repo), "+refs/heads/older:refs/pull/7/head",
                 cwd=self.origin)
        self.git("merge-base", "--is-ancestor", self.before, older)     # it holds the base
        self.assertNotEqual(self.tree(older), self.tree(self.merged))
        self.answer(pr=[self.pull(7, head=older)], run=[self.ran(head=older)])
        log = self.assertNotTested("the trees differ: what landed is not what the pull "
                                   "request's run tested")
        self.assertIn(f"trees: HEAD {self.merged} has {self.tree(self.merged)}, the pull "
                      f"request's head {older} has {self.tree(older)}", log)
        self.assertNotIn("is not an ancestor", log)
        self.assertNotIn("is an ancestor of that head", log)
        self.assertTrue(self.has(older), "origin kept that head: it was fetched")
        self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])

    def test_a_base_the_head_does_not_hold_is_the_full_run(self):
        # The same tree, but the head was not built on the push's `before`
        # (it made the change that landed meanwhile itself): the merge its
        # run tested need not have had this tree.
        self.land(commits=[{"src/code.py": "x = 2\n", "other.txt": "2\n"}],
                  moved={"other.txt": "2\n"})
        self.assertEqual(self.tree(self.merged), self.tree(self.head))
        self.assertNotTested(f"the push's base {self.before} is not an ancestor of the pull "
                             f"request's head {self.head}")
        self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])

    def test_a_whole_clone_is_not_deepened_to_look_for_its_base(self):
        # A whole clone shows all there is: a base the head does not hold
        # is no ancestor at once, and nothing is fetched to look further
        # (--depth would cut the clone).
        self.land(commits=[{"src/code.py": "x = 2\n", "other.txt": "2\n"}],
                  moved={"other.txt": "2\n"}, depth=None)
        log = self.assertNotTested(f"the push's base {self.before} is not an ancestor of the "
                                   f"pull request's head {self.head}")
        self.assertNotIn("a shallow checkout", log)
        self.assertNotIn("ci-scope: git", log)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository", cwd=self.ci), "false")

    def test_no_pull_request_or_several_is_the_full_run(self):
        self.land()
        others = [self.pull(6, head=_OTHER, merged="d" * 40), self.pull(5, merged=None)]
        for pulls, why in (([], "none of the 0 merged pull requests listed has HEAD "
                                f"({self.merged}) as its merge commit"),
                           (others, "none of the 2 merged pull requests listed has HEAD"),
                           ([self.pull(7), self.pull(8, head=_OTHER)] + others,
                            f"2 merged pull requests (#7, #8) have HEAD ({self.merged}) as "
                            "their merge commit")):
            with self.subTest(pulls=[p["number"] for p in pulls]):
                self.answer(pr=pulls)
                self.assertNotTested(why)
                self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])
                self.assertFalse(self.has(self.head), "nothing was fetched")

    def test_a_run_that_did_not_pass_is_the_full_run(self):
        self.land()
        for runs, why in (
                ([self.ran(conclusion="failure")],
                 f"tests.yml run 4242 on {self.head} is 'completed', 'failure': not a success"),
                ([self.ran(conclusion="cancelled")], "is 'completed', 'cancelled': not a success"),
                ([self.ran(status="in_progress", conclusion="")],
                 "is 'in_progress', '': not a success"),
                ([self.ran(status="queued", conclusion=None)],
                 "is 'queued', None: not a success"),
                # Run again, and still going: its last conclusion is not this one's.
                ([self.ran(status="in_progress", conclusion="success")],
                 "is 'in_progress', 'success': not a success"),
                ([self.ran(conclusion="skipped")], "is 'completed', 'skipped': not a success"),
                # An earlier pull request's failed run on the same commit
                # (the commit landed again): a doubt, so the full run.
                ([self.ran(4250), self.ran(4242, conclusion="failure")],
                 "tests.yml run 4242 on"),
                ([], f"no tests.yml run of a pull request is listed for {self.head}"),
                # A run gh was not asked for: of another commit, of a push.
                ([self.ran(head=_OTHER)], "gh run list did not answer with the pull-request "
                                          f"runs of tests.yml on {self.head}"),
                ([self.ran(event="push")], "gh run list did not answer with"),
                # A run listed twice: which entry to believe is a doubt,
                # whatever each says and whichever comes last.
                ([self.ran(conclusion="failure"), self.ran()],
                 "gh run list answered with more than was asked: run 4242 on "
                 f"{self.head} is listed twice"),
                ([self.ran(), self.ran(conclusion="failure")], "run 4242 on "
                                                               f"{self.head} is listed twice"),
                ([self.ran(), self.ran()], f"run 4242 on {self.head} is listed twice"),
                ([self.ran(4250), self.ran(), self.ran(4250)], "run 4250 on "),
                # A passed run of another workflow on that commit: gh's
                # --workflow is not trusted to have left it out.
                ([self.ran(workflow="kit-checks")],
                 "gh run list answered with more than was asked: run 4242 on "
                 f"{self.head} is not a run of the workflow named 'tests'"),
                ([self.ran(4250), self.ran(workflow="kit-checks")],
                 "is not a run of the workflow named 'tests'"),
                ([self.ran(workflow="Tests")], "is not a run of the workflow named 'tests'"),
                ([self.ran(workflow=None)], "is not a run of the workflow named 'tests'")):
            with self.subTest(runs=runs):
                self.answer(run=runs)
                self.assertNotTested(why)
                self.assertEqual([c[:2] for c in self.asked()],
                                 [["pr", "list"], ["run", "list"]])
        self.answer(run=[self.ran()])
        self.assertTested()

    def test_gh_missing_is_the_full_run(self):
        # A PATH with what the script needs but gh.
        self.land()
        self.assertNotTested("no gh command: GitHub cannot be asked", env=self.without("gh"))
        self.assertEqual(self.asked(), [])
        self.assertFalse(self.has(self.head))

    def test_gh_failing_is_the_full_run(self):
        self.land()
        (self.answers / "pr.fail").write_text("")
        log = self.assertNotTested("gh pr list failed (exit 1)")
        # gh's own words, in the log, behind a prefix.
        self.assertIn("ci-scope: gh: gh: Server Error (HTTP 502)\n", log)
        (self.answers / "pr.fail").unlink()
        (self.answers / "run.fail").write_text("")
        log = self.assertNotTested("gh run list failed (exit 1)")
        self.assertIn("ci-scope: gh: gh: Server Error (HTTP 502)\n", log)
        (self.answers / "run.fail").unlink()
        self.assertTested()

    def test_what_gh_says_starts_no_line_of_the_log(self):
        # A line of the step's log that starts with `::` is a command to
        # the Actions runner: whatever gh writes on stderr (an error page,
        # a notice), each line of it is behind the script's prefix, and so
        # is what follows a carriage return.
        self.land()
        command = "::" + "error title=made up::not the script's"
        for name in ("pr", "run"):
            with self.subTest(gh=name, how="fails"):
                (self.answers / f"{name}.fail").write_text(
                    f"{command}\nHTTP 502\n\nfirst\r{command}\n")
                log = self.assertNotTested(f"gh {name} list failed (exit 1)")
                self.assertEqual([ln for ln in log.splitlines() if ln.startswith("ci-scope: gh: ")],
                                 [f"ci-scope: gh: {command}", "ci-scope: gh: HTTP 502",
                                  "ci-scope: gh: ", f"ci-scope: gh: first {command}"])
                self.assertNotRegex(log, r"(?m)^\s*::")
                (self.answers / f"{name}.fail").unlink()
            with self.subTest(gh=name, how="answers"):
                (self.answers / f"{name}.warn").write_text(f"{command}\na notice\n")
                log = self.assertTested()
                self.assertIn(f"ci-scope: gh: {command}\nci-scope: gh: a notice\n", log)
                self.assertNotRegex(log, r"(?m)^\s*::")
                (self.answers / f"{name}.warn").unlink()

    def test_an_answer_that_is_not_what_was_asked_is_the_full_run(self):
        self.land()
        pull, run = self.pull(7), self.ran()
        not_pulls = "gh pr list did not answer with the JSON asked for"
        not_runs = "gh run list did not answer with the pull-request runs of tests.yml"
        for name, answer, why in (
                ("pr", "", not_pulls), ("pr", "<html>Bad gateway</html>", not_pulls),
                ("pr", "null", not_pulls), ("pr", {"pulls": [pull]}, not_pulls),
                ("pr", [[pull]], not_pulls), ("pr", [pull, "7"], not_pulls),
                ("pr", [dict(pull, number="7")], not_pulls),
                ("pr", [dict(pull, number=True)], not_pulls),
                ("pr", [dict(pull, number=0)], not_pulls),
                # Nothing but a number and a commit id may reach $GITHUB_OUTPUT.
                ("pr", [dict(pull, number="7\ncode=no")], not_pulls),
                ("pr", [dict(pull, headRefOid=self.head + "\ncode=no")], not_pulls),
                ("pr", [dict(pull, headRefOid="main")], not_pulls),
                ("pr", [dict(pull, mergeCommit=self.merged)], not_pulls),
                ("pr", [dict(pull, mergeCommit={})], not_pulls),
                ("pr", [{"number": 7, "headRefOid": self.head}], not_pulls),
                ("run", "", not_runs), ("run", "gh: not found", not_runs),
                ("run", {"runs": [run]}, not_runs), ("run", [run, None], not_runs),
                ("run", [dict(run, databaseId="4242")], not_runs),
                ("run", [dict(run, databaseId="4242\ncode=no")], not_runs),
                ("run", [dict(run, databaseId=4242.5)], not_runs),
                ("run", [dict(run, status=["completed"])], not_runs),
                ("run", [{"databaseId": 4242, "status": "completed",
                          "conclusion": "success"}], not_runs),
                # A run that does not say which workflow it is of.
                ("run", [{key: value for key, value in run.items()
                          if key != "workflowName"}], not_runs)):
            with self.subTest(gh=name, answer=answer):
                self.answer(pr=[pull], run=[run])
                self.answer(**{name: answer})
                self.assertNotTested(why)
        self.answer(pr=[pull], run=[run])
        self.assertTested()

    def test_no_token_or_no_repository_asks_nothing(self):
        self.land()
        for without, why in (("GH_TOKEN", "no GH_TOKEN: GitHub cannot be asked which pull "
                                          "request landed this push"),
                             ("GITHUB_REPOSITORY", "GITHUB_REPOSITORY ('') names no repository")):
            with self.subTest(without=without):
                env = dict(self.asking)
                del env[without]
                self.assertNotTested(why, env=env)
                self.assertNotTested(why, env=dict(env, **{without: ""}))
                self.assertEqual(self.asked(), [])
        self.assertNotTested("GITHUB_REPOSITORY ('owner/dev --web') names no repository",
                             env=dict(self.asking, GITHUB_REPOSITORY="owner/dev --web"))
        self.assertEqual(self.asked(), [])

    def test_a_head_that_cannot_be_fetched_is_the_full_run(self):
        self.land()
        self.git("update-ref", "-d", "refs/pull/7/head", cwd=self.origin)
        self.git("gc", "-q", "--prune=now", cwd=self.origin)
        log = self.assertNotTested(f"the pull request's head {self.head} is not in this "
                                   "checkout and could not be fetched")
        # Why: git's own words, each line behind a prefix.
        self.assertIn(f"ci-scope: git fetch --depth=2 origin {self.head} failed (exit 128)", log)
        self.assertRegex(log, r"(?m)^ci-scope: git: (fatal|error): ")
        self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])

    def test_a_deepening_that_fails_is_not_called_no_ancestor(self):
        # A kept workspace has the push's base and the pull request's head
        # but not the commits between them, and origin cannot be reached:
        # the log says the fetch failed and why, not that the base is no
        # ancestor (nothing shows that).
        self.land(commits=[{"src/code.py": f"x = {n}\n"} for n in range(2, 6)])
        self.git("fetch", "-q", "--no-tags", "--depth=1", "origin", self.before, cwd=self.ci)
        self.git("fetch", "-q", "--no-tags", "--depth=2", "origin", self.head, cwd=self.ci)
        self.assertTrue(self.has(self.before) and self.has(self.head))
        self.git("remote", "set-url", "origin", str(self.d / "gone.git"), cwd=self.ci)
        log = self.assertNotTested(
            f"the history of the pull request's head {self.head} could not be fetched: "
            f"whether it holds the push's base {self.before} is not known")
        self.assertIn(self.LOOKING.format(11), log)
        self.assertNotIn(self.LOOKING.format(101), log)
        self.assertIn(f"ci-scope: git fetch --depth=11 origin {self.head} failed (exit 128)", log)
        self.assertRegex(log, r"(?m)^ci-scope: git: fatal: .*gone\.git")
        self.assertNotIn("is not an ancestor", log)
        self.assertNotIn("may have tested another tree", log)
        self.assertEqual([c[:2] for c in self.asked()], [["pr", "list"]])

    def without(self, *missing):
        """A PATH with the gh stand-in and what the script needs, but `missing`."""
        tools = self.d / ("without-" + "-".join(missing))
        tools.mkdir()
        for name in ("git", "python3", "timeout", "sed", "env"):
            if name not in missing:
                (tools / name).symlink_to(shutil.which(name))
        if "gh" not in missing:
            (tools / "gh").symlink_to(self.d / "bin" / "gh")
        return dict(self.asking, PATH=str(tools))

    def test_no_timeout_asks_and_fetches_nothing(self):
        # Without `timeout` nothing can be time-limited: GitHub is not
        # asked, nothing is fetched, and the log says that (not that gh
        # failed, or that a commit is not at origin).
        self.land()
        env = self.without("timeout")
        log = self.assertNotTested("no timeout command: GitHub is not asked without a time "
                                   "limit", env=env)
        self.assertNotIn("failed", log)
        self.assertEqual(self.asked(), [])
        self.assertFalse(self.has(self.head))
        self.assertTested()

    def test_no_timeout_fetches_no_base(self):
        # A landing of two commits: the base is to be fetched first.
        self.land(commits=[{"src/code.py": "x = 2\n"}, {"src/code.py": "x = 3\n"}])
        log = self.assertFull("push", self.before,
                              f"the base {self.before} is not in this checkout and could not "
                              "be fetched", cwd=self.ci, env=self.without("timeout"))
        self.assertIn("ci-scope: no timeout command: nothing is fetched without a time limit",
                      log)
        self.assertNotIn("ci-scope: git", log)
        self.assertEqual(self.asked(), [])
        self.assertFalse(self.has(self.before))
        self.assertTested()

    # ------------------------------------------------------ channels only
    def test_a_landed_promote_is_still_channels_only(self):
        # A promote lands through a pull request too: its push runs the
        # channels tests, as before, and GitHub is not asked.
        self.land(commits=[{"channels.json": PROMOTED}])
        code, log = self.push()
        self.assertEqual(code, "code=no", log)
        self.assertIn(SAID.format(base=self.before), log)
        self.assertEqual(self.asked(), [])

    # ------------------------------------------------------ the token, the time limits
    def test_git_is_given_the_token_for_github_alone(self):
        # The helper `fetch` hands git: the token from the environment, for
        # github.com and no other host, and no helper set elsewhere runs
        # (one that stores would keep the token).
        text = SCOPE.read_text()
        helper = re.search(r"(?m)^CREDENTIAL='(.+)'$", text).group(1)
        self.assertIn('-c credential.helper= -c "credential.https://github.com.helper='
                      '$CREDENTIAL"', text)
        self.assertNotIn("stub", helper)

        def fill(host):
            return subprocess.run(
                ["git", "-c", "credential.helper=!echo another helper ran >&2; :",
                 "-c", "credential.helper=", "-c", f"credential.https://github.com.helper={helper}",
                 "credential", "fill"], input=f"protocol=https\nhost={host}\n\n", cwd=self.d,
                env=env, text=True, capture_output=True, timeout=60)
        # No program to ask for a password either: git must fail instead.
        env = dict(self.env, GH_TOKEN="stub", GIT_ASKPASS="")
        env.pop("SSH_ASKPASS", None)
        r = fill("github.com")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("username=x-access-token", r.stdout.splitlines())
        self.assertIn("password=stub", r.stdout.splitlines())
        self.assertNotIn("another helper ran", r.stderr)
        for host in ("example.com", "gist.github.com", "github.com.example.com"):
            r = fill(host)
            self.assertNotEqual(r.returncode, 0, host)
            self.assertNotIn("stub", r.stdout + r.stderr)

    def test_every_question_and_fetch_is_time_limited(self):
        code = [ln for ln in SCOPE.read_text().splitlines() if not ln.lstrip().startswith("#")]
        # gh runs in `ask` alone, and both questions go through it.
        gh = [ln.strip() for ln in code
              if re.search(r"(^|[\s;&|(])gh\s", ln) and "command -v gh" not in ln
              and not ln.strip().startswith("relay gh ")]
        # A minute, then stopped; killed five seconds later if it goes on.
        self.assertEqual(gh, ['{ said="$(GH_PROMPT_DISABLED=1 timeout -k 5 60 gh "$@" 2>&1 >&3 3>&-)"; '
                              'status=$?; } 3>&1'])
        asks = [ln.strip().split(" --repo")[0] for ln in code
                if re.search(r"\b(pr|run) list --repo\b", ln)]
        self.assertEqual(asks, ['pulls="$(ask pr list', 'runs="$(ask run list'])
        fetches = [ln.strip() for ln in code if re.search(r"\bgit\b.*\bfetch\b", ln)
                   and not ln.strip().startswith("note ")]
        self.assertEqual(len(fetches), 1, fetches)
        self.assertTrue(fetches[0].startswith(
            'said="$(GIT_TERMINAL_PROMPT=0 timeout -k 5 120 git '), fetches)
        # `timeout` runs nothing else, and never without the kill.
        limits = [ln.strip() for ln in code
                  if re.search(r"\btimeout\b", ln) and "command -v timeout" not in ln
                  and "no timeout command" not in ln]
        self.assertEqual(limits, fetches + gh)       # as they stand in the script
        # gh's answers are read without taxjson, or anything beside the script.
        readers = [ln.strip() for ln in code if "python3" in ln and "command -v" not in ln]
        self.assertEqual(len(readers), 2, readers)
        for ln in readers:
            self.assertTrue(ln.startswith('python3 -I -c "$READ_'), ln)

    def test_the_workflow_it_names_is_tests_yml(self):
        # Every run gh lists must say it is of the workflow named here:
        # the `name:` of the workflow whose file gh is asked for.
        name = re.search(r"(?m)^WORKFLOW_NAME=(\S+)$", SCOPE.read_text()).group(1)
        workflow = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        self.assertEqual(re.findall(r"(?m)^name: *(.+)$", workflow), [name])
        self.assertEqual(name, "tests")


if __name__ == "__main__":
    unittest.main()
