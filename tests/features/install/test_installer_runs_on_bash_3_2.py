"""The installer runs on bash 3.2, the bash of stock macOS.

The installer is run by the `bash` a Mac has, 3.2, where nothing bash 4
added exists: `$BASHPID` is unset, so under `set -u` its expansion stops
the shell; and bash 3.2 reads a `$(...)` by counting parentheses, so the
`)` of a bare case pattern ends it. No bash 3.2 runs here: bash 5 with
BASHPID unset stands in for it, and the installer's text is read as bash
3.2 reads a `$(...)`. Local made-up repositories and python stand-ins
only.
"""
import re
import subprocess
import unittest

from _support.release_channel_repos import REPO
from _support.release_upgrades import _Upgrades
from taxjson.lib import versions as vs

INSTALLER = REPO / "install.sh"
# What stands for $BASHPID on bash 3.2: the parent of a sh that takes the
# place of the $(...)'s own process, which is the shell that expands it.
FALLBACK = "$(exec sh -c 'echo \"$PPID\"')"


def _bash(script):
    r = subprocess.run(["bash", "-c", script], capture_output=True,
                       text=True, stdin=subprocess.DEVNULL, timeout=60)
    return r


def _close(text, i, open_, close):
    """The index after the `close` that ends what opened just before i,
    found as bash 3.2 finds it: backslashes, quotes and nested `$(`,
    `${`, `$[` skipped, parentheses counted, nothing else understood."""
    depth = 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if open_ == close:                  # inside "..." or `...`
            if ch == close:
                return i + 1
            if ch == "$" and text[i + 1:i + 2] in ("(", "{"):
                o = text[i + 1]
                i = _close(text, i + 2, o, {"(": ")", "{": "}"}[o])
                continue
        elif ch == close:
            depth -= 1
            if depth == 0:
                return i + 1
        elif ch == open_:
            depth += 1
        elif ch == "'":
            i = text.index("'", i + 1) + 1
            continue
        elif ch in "\"`":
            i = _close(text, i + 1, ch, ch)
            continue
        elif ch == "$" and text[i + 1:i + 2] in ("(", "{", "["):
            o = text[i + 1]
            i = _close(text, i + 2, o, {"(": ")", "{": "}", "[": "]"}[o])
            continue
        i += 1
    raise AssertionError(f"no end for the {open_!r} before {i}")


def _substitutions(text):
    """(line, body) of each `$(...)` of TEXT as bash 3.2 reads it; not
    `$((`, and not one in a comment."""
    i = text.find("$(")
    while i >= 0:
        start = text.rfind("\n", 0, i) + 1
        if text[i + 2] != "(" and not re.search(r"(^|\s)#", text[start:i]):
            end = _close(text, i + 2, "(", ")")
            yield text.count("\n", 0, i) + 1, text[i + 2:end - 1]
        i = text.find("$(", i + 2)


class TestNothingBash32Lacks(unittest.TestCase):

    def setUp(self):
        self.text = INSTALLER.read_text(encoding="utf-8")

    def test_bashpid_is_read_only_with_a_default(self):
        bare = re.findall(r"\$BASHPID|\$\{BASHPID(?!:-)", self.text)
        self.assertEqual(bare, [], "bash 3.2 has no BASHPID, and the "
                         "installer runs under set -u: ${BASHPID:-...}")

    def test_the_fallback_names_the_same_process_as_bashpid(self):
        r = _bash(f'( fb="{FALLBACK}"; echo "$$ $BASHPID $fb"; true )')
        self.assertEqual(r.returncode, 0, r.stderr)
        top, bashpid, fallback = r.stdout.split()
        self.assertNotEqual(bashpid, top)          # (a subshell: its own)
        self.assertEqual(fallback, bashpid)

    def test_the_lock_line_names_its_subshell_with_or_without_bashpid(self):
        lines = [line.strip() for line in self.text.splitlines()
                 if "${BASHPID:-" in line]
        self.assertEqual(len(lines), 1, lines)
        line = lines[0]
        self.assertIn(FALLBACK, line)
        name = re.match(r"([A-Z_]+)=", line).group(1)
        for unset in ("", "unset BASHPID; "):
            with self.subTest(bash_3_2=bool(unset)):
                r = _bash(f'( real=$BASHPID; {unset}set -u; {line}; '
                          f'echo "$$ $real ${name}"; true )')
                self.assertEqual(r.returncode, 0, r.stderr)
                top, real, got = r.stdout.split()
                self.assertNotEqual(real, top)
                self.assertEqual(got, real)

    def test_every_command_substitution_ends_where_bash_3_2_ends_it(self):
        found = list(_substitutions(self.text))
        self.assertGreater(len(found), 100)
        cut = []
        for line, body in found:
            r = subprocess.run(["bash", "-n", "-c", body],
                               capture_output=True, text=True, timeout=60)
            if r.returncode:
                cut.append(f"line {line}: {body[:60]!r}")
        self.assertEqual(cut, [], "bash 3.2 ends these $(...) early: a "
                         "case pattern inside one is written (pattern)")

    def test_the_reader_sees_a_bare_case_pattern_end_one(self):
        # (the check above is not blind: the form bash 3.2 cannot read)
        text = 'x="$(case "$f" in 0) echo a ;; *) echo b ;; esac)"\n'
        [(_, body)] = list(_substitutions(text))
        self.assertEqual(body, 'case "$f" in 0')
        [(_, body)] = list(_substitutions(
            text.replace(" 0)", " (0)").replace(" *)", " (*)")))
        self.assertTrue(body.endswith("esac"), body)


class TestTheHelperCopysLock(_Upgrades):
    """v0.1.0, the release asked for, has no version commands: v0.5.0 is
    built beside it to run them, by a subshell of the installer. That
    build's lock names the subshell, alive for as long as it builds; on
    bash 3.2 too."""

    def held(self, *args, bash_3_2, **env):
        self.hold.write_text("")
        argv = ["bash", str(INSTALLER), *args]
        if bash_3_2:
            argv = ["bash", "-c", 'unset BASHPID; . "$0" "$@"',
                    str(INSTALLER), *args]
        return subprocess.Popen(
            argv, env=self.env(**env), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, stdin=subprocess.DEVNULL)

    def test_another_build_of_it_is_refused_while_it_builds(self):
        for bash_3_2 in (False, True):
            with self.subTest(bash_3_2=bash_3_2):
                self.tearDown()
                self.setUp()
                self.real_release("v0.5.0")
                p = self.held("--version", "v0.1.0", bash_3_2=bash_3_2,
                              STUB_HOLD_AT="mv:*/v0.5.0/.taxjson-pinned")
                try:
                    self.wait_for(self.reached, p)
                    holder = (self.versions / ".v0.5.0.lock" / "pid"
                              ).read_text().split()[0]
                    self.assertNotEqual(holder, str(p.pid))
                    r = self.installer("--add", "v0.5.0")
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("Another install of v0.5.0 is running "
                                  f"(process {holder})", r.stderr)
                finally:
                    self.hold.unlink()
                    out, _ = p.communicate(timeout=120)
                self.assertEqual(p.returncode, 0, out)
                self.assertNotIn("unbound variable", out)
                self.assertNotIn("could not be built", out)
                self.assertEqual(self.default_is(), "v0.1.0")
                self.assertEqual(
                    (self.versions / vs.MANAGER_PTR).read_text(), "v0.5.0\n")


if __name__ == "__main__":
    unittest.main()
