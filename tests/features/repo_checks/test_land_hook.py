"""How main is published (backlog TJ-6405): `house land`, the maintainer's
shared command, with the pre-push PII gate as this repository's own step.

- house.toml names scripts/hooks/land as the `land` hook;
- the hook runs scripts/hooks/pre-push on exactly what the landing
  publishes, and refuses what it refuses;
- release.sh and promote.sh land through the command alone, and nothing
  pushes main straight.

What house land does with a pull request, its checks and the merge is
tested with the command. git remotes here are local bare repositories, and
`gh` and `house` are stand-ins on PATH. Every value is synthetic.
"""
import re
import shutil
import subprocess
import tomllib
import unittest

import _paths
from _support.release_repo import _NAME, _Sandbox

REPO = _paths.REPO
Z = "0" * 40
BRANCH = "land/20260102-030405-0123abcde"


class _Hook(_Sandbox):
    """A dev clone of a bare origin with the hook, the gate and house.toml."""

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.dev = self.d / "dev"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.dev))
        self.git(self.dev, "symbolic-ref", "HEAD", "refs/heads/main")
        (self.dev / "scripts" / "hooks").mkdir(parents=True)
        for f in ("check-pii.sh", "hooks/pre-push", "hooks/land"):
            shutil.copy(REPO / "scripts" / f, self.dev / "scripts" / f)
        shutil.copy(REPO / "house.toml", self.dev / "house.toml")
        self.commit("f.txt", "0\n", "start")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.git(self.dev, "fetch", "-q", "origin")
        self.base = self.git(self.dev, "rev-parse", "HEAD")

    def commit(self, name, text, message):
        (self.dev / name).write_text(text)
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", message)

    def hook(self, **told):
        """The hook, told what house land tells it (a None is left out)."""
        env = dict(self.env, HOUSE_LAND_BASE=self.base, HOUSE_LAND_BRANCH=BRANCH,
                   HOUSE_LAND_HEAD=self.git(self.dev, "rev-parse", "HEAD"))
        env.update(told)
        with open(self.dev / "house.toml", "rb") as f:
            words = tomllib.load(f)["hooks"]["land"].split()
        return subprocess.run(words, cwd=self.dev, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL,
                              env={k: v for k, v in env.items() if v is not None})


class TestTheHook(_Hook):
    def test_what_is_clean_passes(self):
        self.commit("f.txt", "a change\n", "a change")
        r = self.hook()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_gate_is_told_the_new_branch_and_the_newest_commit(self):
        # Through bash: the stub has no executable bit.
        gate = self.dev / "scripts" / "hooks" / "pre-push"
        gate.write_text(f"echo \"$@\" > {self.d}/args; cat > {self.d}/stdin\n")
        gate.chmod(0o644)
        self.commit("f.txt", "a change\n", "a change")
        r = self.hook()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.d / "args").read_text(), f"origin {self.origin}\n")
        head = self.git(self.dev, "rev-parse", "HEAD")
        self.assertEqual((self.d / "stdin").read_text(),
                         f"refs/heads/main {head} refs/heads/{BRANCH} {Z}\n")

    def test_a_private_value_in_any_commit_it_would_push_is_refused(self):
        self.commit("f.txt", f"for {_NAME}\n", "one")
        self.commit("f.txt", "for nobody\n", "two")
        r = self.hook()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("pre-push gate refused — nothing pushed", r.stderr)

    def test_a_private_value_in_a_message_or_the_branchs_name_is_refused(self):
        self.commit("f.txt", "a change\n", "a change")
        name = _NAME.replace(" ", "").lower()
        self.deny.write_text(self.deny.read_text() + name + "\n")
        self.assertEqual(self.hook().returncode, 0)
        self.assertEqual(self.hook(HOUSE_LAND_BRANCH=f"land/{name}").returncode, 1)
        self.commit("f.txt", "another\n", f"a change for {_NAME}")
        self.assertEqual(self.hook().returncode, 1)

    def test_it_refuses_when_it_is_not_told_what_is_pushed(self):
        self.commit("f.txt", "a change\n", "a change")
        for v in ("HOUSE_LAND_BASE", "HOUSE_LAND_HEAD", "HOUSE_LAND_BRANCH"):
            for value in (None, ""):
                with self.subTest(variable=v, value=value):
                    r = self.hook(**{v: value})
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn(f"{v} is not set", r.stderr)

    def test_it_refuses_without_the_gate_or_its_scanner(self):
        self.commit("f.txt", "a change\n", "a change")
        for f in ("scripts/hooks/pre-push", "scripts/check-pii.sh"):
            with self.subTest(missing=f):
                p = self.dev / f
                saved = p.read_bytes()
                p.unlink()
                r = self.hook()
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"{f} is missing", r.stderr)
                p.write_bytes(saved)
                p.chmod(0o755)


class TestTheScriptsLandWithIt(unittest.TestCase):
    def test_house_land_waits_and_nothing_pushes_main_straight(self):
        for f, line in (("release.sh", "  house land"), ("promote.sh", "rc=0; house land || rc=$?")):
            lines = (REPO / "scripts" / f).read_text().splitlines()
            code = [ln for ln in lines if not ln.lstrip().startswith("#")]
            with self.subTest(script=f):
                self.assertEqual([ln for ln in code if re.match(r"\s*(rc=0; )?house ", ln)], [line])
                self.assertFalse([ln for ln in code
                                  if re.search(r"git push\b.*\bmain\b", ln) and "echo" not in ln])


if __name__ == "__main__":
    unittest.main()
