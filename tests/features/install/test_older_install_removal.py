"""`tjs uninstall --older-install`: the user's own removal of the folder
an install made before the copies left behind.

`tjs upgrade` converts such an install and leaves its folder untouched.
This command removes it: refused while anything still leads into it; it
shows what the folder holds beside the release's own files, then asks
(a pipe needs --yes); the folder is marked, renamed aside and emptied
without following a link or changing a file's mode; a removal that was
stopped is finished by the next one. Local made-up repositories and
python stand-ins only.
"""
import os
import subprocess
from pathlib import Path
from unittest import mock

from _support.release_upgrades import _Upgrades, snapshot
from taxjson.lib import older_install as oi

CMD = ("uninstall", "--older-install")


class _Converted(_Upgrades):
    """A machine whose older install (v0.2.0) was converted."""

    def setUp(self):
        super().setUp()
        self.old_layout("v0.2.0")
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def remove(self, *args, stdin=None, **env):
        return self.run_tjs(*CMD, *args, stdin=stdin, **env)

    def beside(self):
        return sorted(os.listdir(self.old.parent))


class TestRemoval(_Converted):

    def test_an_untouched_install_of_the_older_installer_is_removed(self):
        # The folder as the installer of that layout really makes it.
        self.tearDown()
        _Upgrades.setUp(self)
        r = self.old_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.upgrade(ok=True)
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout
        self.assertIn(f"The older install:\n  {self.old}\n", out)
        self.assertIn("its checkout is at the tag v0.2.0", out)
        # What was compared, in numbers; what was found; never a
        # verdict; and what the look cannot see, on the page itself.
        flat = " ".join(out.split())
        # The made-up release's tracked files (tests/_support/
        # release_channel_repos.py _Repos): f.txt, CHANGELOG.md, install.sh,
        # house.toml and the scripts promote.sh runs with (promote.sh,
        # check-pii.sh, hooks/pre-push, hooks/land, github-ci.sh,
        # release-versions.sh). 10: house land's hook and the house.toml
        # that names it took the place of land.sh (backlog TJ-6405);
        # scripts/release-versions.sh is among them again, since promote.sh
        # sources it for the tripwire's read (backlog TJ-5884; it left with
        # TJ-5863); a real release's count is its own git's.
        self.assertIn("Compared: 10 files of the release against git (0 "
                      "changed), 0 other files outside venv/;", flat)
        self.assertIn("against 1 package list(s).", flat)
        self.assertIn("Among what was compared, nothing was found beside "
                      "the release's own files and what the installer and "
                      "Python make.", flat)
        self.assertNotIn("Found nothing", out)
        self.assertIn("This look cannot see: a commit that no branch, tag, "
                      "stash or reflog names any more;", flat)
        self.assertIn("a wrapper script, an alias or a cron line elsewhere "
                      "that starts this install by its path (it stops "
                      "working)", flat)
        for line in out.splitlines():
            self.assertLess(len(line), 117 + max(0, len(str(self.old)) - 40),
                            line)
        self.assertIn(f"older install removed: {self.old}", out)
        self.assertEqual(self.beside(), ["taxjson-versions"])
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")
        self.assertIsNone(self.listed()["old_install"])
        # Again: there is none.
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"no older install found ({self.old})", r.stderr)

    def test_it_shows_what_it_found_then_asks(self):
        for n in range(15):
            (self.old / f"notes-{n:02}.txt").write_text("mine\n")
        # (a commit and a stash of the user's come first on the page, and
        # a name with a terminal's escape and a newline is printed safe)
        (self.old / "f.txt").write_text("my work\n")
        self.git(self.old, "stash", "-q")
        (self.old / "a\x1b[2Jb\nc.txt").write_text("")
        before = snapshot(self.old)
        # A pipe without --yes: shown, refused, nothing touched.
        r = self.remove()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("  Found beside the release's own files and what the "
                      "installer and Python make (18):", r.stdout)
        found = r.stdout.split("Python make (18):\n")[1].splitlines()
        self.assertIn("commit(s) in its repository", found[0])
        self.assertTrue(any("1 stash(es)" in x for x in found[:4]), found[:4])
        self.assertIn("    not a file of the release: a\\x1b[2Jb\\nc.txt",
                      r.stdout)
        self.assertNotIn("\x1b", r.stdout)
        self.assertIn("    ... and 6 more", r.stdout)
        # What an installer's checkout never holds (here a stash): --yes
        # does not answer for it on a pipe; on a terminal it is asked,
        # --yes or not.
        for args in ((), ("--yes",)):
            r = self.remove(*args)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("--yes does not answer for that", r.stderr)
            self.assertIn("Answer the question on a terminal, or remove "
                          "the folder by hand", r.stderr)
            self.assertEqual(snapshot(self.old), before)
        from taxjson.cli import versions as cli
        import argparse
        import sys
        asked = mock.Mock(return_value="n")
        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(sys, "stdin",
                                  mock.Mock(isatty=lambda: True)), \
                mock.patch.object(cli, "_ask_logged", asked), \
                mock.patch.object(cli._out, "put", lambda *a, **k: None), \
                self.assertRaises(SystemExit):
            cli.cmd_uninstall(argparse.Namespace(
                version=None, yes=True, older_install=True))
        asked.assert_called_once()
        self.assertEqual(snapshot(self.old), before)
        # The stash dropped, the page holds files only: with --yes that
        # is the user's decision: removed.
        self.git(self.old, "stash", "drop", "-q")
        r = self.remove()
        self.assertIn("Pass --yes to delete it: tjs uninstall "
                      "--older-install --yes", r.stderr)
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.old.exists())

    def test_caches_are_listed_after_everything_else(self):
        for n in range(40):
            d = self.old / ".mypy_cache" / "3.12"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"c{n:02}.json").write_text("{}")
        (self.old / "mytaxes").mkdir()
        (self.old / "mytaxes" / "taxjson.toml").write_text("")
        page = oi.said(oi.look(self.old))
        at = page.index("    not a file of the release: mytaxes/taxjson.toml")
        self.assertLess(at, page.index(
            "    not a file of the release: .mypy_cache/3.12/c00.json"))
        self.assertIn("    ... and 29 more", page)

    def test_a_folder_of_mode_000_in_it_is_removed(self):
        if os.geteuid() == 0:
            self.skipTest("a folder's mode does not stop uid 0")
        for name, mode in (("private", 0), ("dropbox", 0o300)):
            d = self.old / name
            (d / "deep").mkdir(parents=True)
            (d / "deep" / "f.txt").write_text("x\n")
            (d / "deep").chmod(mode)
            d.chmod(mode)
        # What is in them was not looked at: --yes does not answer for
        # it on a pipe; answered on a terminal, they are removed too.
        before = snapshot(self.old / "venv")
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Not looked at (2):", r.stdout)
        self.assertIn("or what could not be looked at: --yes does not "
                      "answer for that", r.stderr)
        self.assertEqual(snapshot(self.old / "venv"), before)
        self.assertTrue((self.old / "private").is_dir())
        self.answer_on_a_terminal("y")
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def answer_on_a_terminal(self, answer):
        from taxjson.cli import versions as cli
        import argparse
        import sys
        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(sys, "stdin",
                                  mock.Mock(isatty=lambda: True)), \
                mock.patch.object(cli, "_ask_logged", lambda q: answer), \
                mock.patch.object(cli._out, "put", lambda *a, **k: None):
            cli.cmd_uninstall(argparse.Namespace(
                version=None, yes=True, older_install=True))

    def test_what_git_could_not_list_is_not_answered_by_yes(self):
        # git reads HEAD and not the index: the release's files cannot
        # be listed, so a file of the user's is not named on the page.
        (self.old / "mytaxes").mkdir()
        (self.old / "mytaxes" / "2025.csv").write_text("mine\n")
        (self.old / ".git" / "index").write_text("garbage")
        before = snapshot(self.old)
        for args in ((), ("--yes",)):
            r = self.remove(*args)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            flat = " ".join(r.stdout.split())
            self.assertIn("Compared: no file against a release;", flat)
            self.assertIn("The files outside venv/ could NOT be compared "
                          "with a release", flat)
            self.assertNotIn("nothing was found", flat)
            self.assertIn("git could not list the release's files", flat)
            self.assertIn("--yes does not answer for that", r.stderr)
            self.assertEqual(snapshot(self.old), before)

    def test_a_removal_stopped_before_it_deleted_anything_is_put_back(self):
        # Killed after the rename aside, before the listing agreed: the
        # mark says nothing is deleted yet. The next run puts the folder
        # back, with the file that came late; it never finishes it.
        aside = self.old.parent / oi.ASIDE
        (self.old / oi.MARK).write_text(oi._mark_text(self.old, True))
        (self.old / "late.txt").write_text("mine\n")
        self.old.rename(aside)
        said = [p for p in self.listed()["problems"] if str(aside) in p]
        self.assertTrue(said and "was stopped before it deleted anything"
                        in said[0] and "puts it back at its place"
                        in said[0], said)
        r = self.remove()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("was stopped before it deleted anything: the folder "
                      f"is back at its place ({self.old})", r.stdout)
        self.assertEqual((self.old / "late.txt").read_text(), "mine\n")
        self.assertFalse((self.old / oi.MARK).exists())
        self.assertIn("not a file of the release: late.txt", r.stdout)
        self.assertEqual(self.beside(), ["taxjson", "taxjson-versions"])
        # Killed between the rename back and the mark's removal: a mark
        # in the folder at its place harms nothing.
        (self.old / oi.MARK).write_text(oi._mark_text(self.old, True))
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def test_a_pipe_where_a_record_is_read_never_hangs(self):
        info = next((self.old / "venv" / "lib").glob(
            "python*/site-packages/taxjson-*.dist-info"))
        for name in ("RECORD", "direct_url.json"):
            (info / name).unlink()
            os.mkfifo(info / name)
        self.assertIn("a pipe: ", "\n".join(oi.look(self.old)["found"]))
        said = [p for p in self.listed()["problems"] if "has a venv/" in p]
        self.assertIn("its venv is not an install of this folder", said[0])
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_a_folder_pip_wrote_percent_encoded(self):
        # A space, an accent and a plus in the path: pip's record has
        # them percent-encoded.
        from urllib.parse import quote
        real = self.d / "old tj+é" / "taxjson"
        real.parent.mkdir()
        self.old.rename(real)
        rec = next((real / "venv" / "lib").glob(
            "python*/site-packages/taxjson-*.dist-info/direct_url.json"))
        rec.write_text('{"dir_info": {"editable": true}, "url": "file://%s"}'
                       % quote(str(real)))
        self.assertIn("%20", rec.read_text())
        r = self.remove("--yes", TAXJSON_DIR=str(real))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(real.exists())

    def test_it_never_follows_a_link_or_changes_a_files_mode(self):
        outside = self.d / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        secret = outside / "secret.txt"
        secret.write_text("mine\n")
        secret.chmod(0o400)
        # A link to a folder outside, a hard link to a file outside, and
        # a folder that cannot be written.
        (self.old / "venv" / "lib" / "data").symlink_to(outside)
        os.link(secret, self.old / "venv" / "lib" / "also-secret.txt")
        locked = self.old / "venv" / "lib" / "locked"
        locked.mkdir()
        (locked / "a.py").write_text("")
        locked.chmod(0o555)
        before = snapshot(outside)
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.old.exists())
        self.assertEqual(snapshot(outside), before)
        self.assertEqual(secret.stat().st_mode & 0o777, 0o400)
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def test_the_place_in_another_spelling(self):
        r = self.remove("--yes", TAXJSON_DIR=f"{self.old}/.")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.old.exists())
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def test_a_removal_that_was_stopped_is_finished_by_the_next(self):
        # What a killed removal leaves: the folder at the aside name,
        # part of it gone, carrying the mark.
        aside = self.old.parent / oi.ASIDE
        (self.old / oi.MARK).write_text(f"{oi.SIGN}\nfrom {self.old}\n")
        self.old.rename(aside)
        import shutil
        shutil.rmtree(aside / ".git")
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("a removal of the older install was stopped before it "
                      "finished: finishing it", r.stdout)
        self.assertIn("removed.", r.stdout)
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def test_a_folder_at_the_aside_name_that_is_not_its_own(self):
        # A folder of the user's at that very name (no mark, or a mark
        # of their own making): left, said in one line, and no bar to
        # the removal, which takes a free name.
        mine = self.old.parent / oi.ASIDE
        mine.mkdir()
        (mine / "work.txt").write_text("mine\n")
        (mine / oi.MARK).write_text("something else\n")
        # A mark that names another folder, a copy the user made of a
        # stopped removal (NAME.bak), and a stale mark of a year ago for
        # a folder elsewhere: none is this removal's.
        other = self.old.parent / (oi.ASIDE + ".7")
        other.mkdir()
        (other / "keep.txt").write_text("mine\n")
        (other / oi.MARK).write_text(f"{oi.SIGN}\nfrom /somewhere/else\n")
        bak = self.old.parent / (oi.ASIDE + ".bak")
        bak.mkdir()
        (bak / "rescued.txt").write_text("mine\n")
        (bak / oi.MARK).write_text(f"{oi.SIGN}\nfrom {self.old}\n")
        # An empty folder at an exact aside name (a removal stopped
        # between the mark and the folder): simply gone, nothing said.
        hollow = self.old.parent / (oi.ASIDE + ".1")
        hollow.mkdir()
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for left in (mine, other, bak):
            self.assertIn(f"! {left} is not a folder this command left",
                          r.stdout)
        self.assertNotIn("finishing", r.stdout)
        self.assertEqual((mine / "work.txt").read_text(), "mine\n")
        self.assertEqual((other / "keep.txt").read_text(), "mine\n")
        self.assertEqual((bak / "rescued.txt").read_text(), "mine\n")
        self.assertFalse(self.old.exists())
        self.assertEqual(self.beside(), [
            oi.ASIDE, oi.ASIDE + ".7", oi.ASIDE + ".bak",
            "taxjson-versions"])

    def test_what_cannot_be_removed_is_said_and_the_rest_is_gone(self):
        # (in this process: one file's removal fails, as a file that is
        # not this user's to remove would)
        stuck = "pyvenv.cfg"
        real = os.unlink

        def unlink(path, *a, **k):
            if str(path).endswith(stuck):
                raise PermissionError(13, "Operation not permitted")
            return real(path, *a, **k)
        with mock.patch.object(os, "unlink", unlink):
            left = oi.remove(self.old)
        aside = self.old.parent / oi.ASIDE
        self.assertEqual(left, [f"{aside}/venv/{stuck} (Operation not "
                                f"permitted)"])
        self.assertFalse(self.old.exists())
        self.assertFalse((aside / ".git").exists())
        self.assertTrue((aside / oi.MARK).is_file())
        # No later command takes what is left for an install; the next
        # removal finishes it.
        self.assertIsNone(self.listed()["old_install"])
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("finishing it", r.stdout)
        self.assertEqual(self.beside(), ["taxjson-versions"])

    def test_the_place_is_a_link_and_a_folder_very_deep(self):
        # The folder lives elsewhere; the place is a link to it. Asides
        # and marks are beside the REAL folder; the link that is left
        # dangling is said.
        real = self.d / "elsewhere" / "taxjson"
        real.parent.mkdir()
        self.old.rename(real)
        self.old.symlink_to(real)
        # (the venv's own record names the folder it was made in)
        info = (real / "venv" / "lib" / "python3.12" / "site-packages"
                / "taxjson-0.0.0.dist-info" / "direct_url.json")
        info.write_text(info.read_text().replace(str(self.old), str(real)))
        # ... and 1,200 folders deep in it (no recursion in the removal).
        deep = real / "venv" / "lib"
        fd = os.open(deep, os.O_RDONLY)
        try:
            for _ in range(1200):
                os.mkdir("d", dir_fd=fd)
                nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
                os.close(fd)
                fd = nxt
        finally:
            os.close(fd)
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(real.exists())
        self.assertEqual(os.listdir(real.parent), [])
        self.assertTrue(self.old.is_symlink())
        self.assertIn(f"! {self.old} is a link that leads nowhere now",
                      r.stdout)

    def test_a_special_file_is_named_by_its_kind_and_removed(self):
        os.mkfifo(self.old / "queue")
        (self.old / "f.txt").unlink()
        os.mkfifo(self.old / "f.txt")
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("    a pipe: queue", r.stdout)
        self.assertIn("    a pipe: f.txt", r.stdout)
        self.assertFalse(self.old.exists())


class TestWhatItRefuses(_Upgrades):

    def remove(self, *args, **env):
        return self.run_tjs(*CMD, *args, **env)

    def refused(self, r, *needles, old=None):
        old = old or self.old
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        for needle in needles:
            self.assertIn(needle, r.stderr)
        self.assertTrue((old / "venv" / "bin" / "tjs").is_file())
        self.assertEqual([n for n in os.listdir(old.parent)
                          if n.startswith(oi.ASIDE)], [])

    def test_a_machine_that_was_not_converted(self):
        old = self.old_layout("v0.2.0")
        before = snapshot(old)
        self.refused(self.remove("--yes"),
                     "the older install is what this machine still runs: "
                     "not removed", "`tjs upgrade` converts it first")
        self.assertEqual(snapshot(old), before)

    def test_a_tjs_that_still_leads_into_it(self):
        self.old_layout("v0.2.0")
        self.upgrade(ok=True, TAXJSON_BIN=str(self.d / "mybin"))
        link = self.launchers / "tjs"
        self.refused(self.remove("--yes"),
                     "the older install is still in use: not removed",
                     f"{link} leads into it", "Nothing was touched.")

    def test_a_script_on_path_that_names_it_through_home(self):
        self.old_layout("v0.2.0", links=False)
        self.upgrade(ok=True)
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "taxjson").write_text(
            '#!/bin/sh\nexec ~/.local/share/taxjson/venv/bin/taxjson "$' '@"\n')
        self.refused(self.remove("--yes",
                                 PATH=f"{mybin}:{self.env()['PATH']}"),
                     f"{mybin / 'taxjson'} is a script that names it")

    def test_the_place_is_a_link_and_a_script_names_it_as_spelled(self):
        old = self.old_layout("v0.2.0", links=False)
        real = self.d / "elsewhere" / "taxjson"
        real.parent.mkdir()
        old.rename(real)
        old.symlink_to(real)
        rec = next((real / "venv" / "lib").glob(
            "python*/site-packages/taxjson-*.dist-info/direct_url.json"))
        rec.write_text(rec.read_text().replace(str(old), str(real)))
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "tjs").write_text(
            f'#!/bin/sh\nexec "{old}/venv/bin/tjs" "$' '@"\n')
        (mybin / "tjs").chmod(0o755)
        path = f"{mybin}:{self.env()['PATH']}"
        # The installer, `tjs versions` and the removal say the same.
        r = self.upgrade(ok=True, PATH=path)
        self.assertIn(f"It STILL runs when this is typed:\n     "
                      f"{mybin / 'tjs'}\n", r.stdout)
        line = [p for p in self.listed(PATH=f"{self.bin}:{path}")["problems"]
                if "older install" in p]
        self.assertIn("STILL runs it", line[0])
        self.refused(self.remove("--yes", PATH=path),
                     f"{mybin / 'tjs'} is a script that names it", old=real)

    def test_a_tjs_that_cannot_be_read_or_is_no_script(self):
        if os.geteuid() == 0:
            self.skipTest("a file's mode does not stop uid 0")
        self.old_layout("v0.2.0", links=False)
        self.upgrade(ok=True)
        for kind, why in (("closed", "it cannot be read"),
                          ("binary", "it is a program, not a script, too "
                                     "long to read whole")):
            with self.subTest(kind=kind):
                mybin = self.d / kind
                mybin.mkdir()
                exe = mybin / "tjs"
                exe.write_bytes(b"\x7fELF\0" + b"\0" * 200000)
                exe.chmod(0o111 if kind == "closed" else 0o755)
                self.refused(
                    self.remove("--yes", PATH=f"{mybin}:{self.env()['PATH']}"),
                    f"whether {exe} runs the older install could not be "
                    f"told ({why})", f"take {mybin} off PATH")

    def test_taxjson_dir_is_taken_as_typed(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        r = self.remove("--yes", TAXJSON_DIR=f"{old} ")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no older install found", r.stderr)
        self.assertTrue((old / "venv" / "bin" / "tjs").is_file())

    def test_a_program_of_it_that_is_running(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        prog = old / "venv" / "bin" / "taxjson-wait"
        prog.write_text(f"#!/bin/sh\nwhile [ -e '{self.hold}' ]; do sleep "
                        "0.05; done\n")
        prog.chmod(0o755)
        self.hold.write_text("")
        p = subprocess.Popen([str(prog)], stdin=subprocess.DEVNULL,
                             env=self.env())
        try:
            self.refused(self.remove("--yes"),
                         f"a program of it is running (process {p.pid})")
        finally:
            self.hold.unlink()
            p.wait(timeout=60)
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_shell_that_stands_in_it(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        self.refused(self.run_tjs(*CMD, "--yes", cwd=old / "venv"),
                     "the older install is still in use: not removed",
                     "this shell's working folder is inside it: cd out of "
                     "it")

    def test_its_tjs_is_the_manager(self):
        old = self.old_layout("v0.2.0")
        exe = old / "venv" / "bin" / "tjs"
        exe.write_text(self.tjs.read_text().replace(str(self.tjs), str(exe)))
        self.upgrade(ok=True, TAXJSON_MANAGER=str(exe))
        self.refused(self.remove("--yes"),
                     "its tjs runs the version commands for every copy")

    def test_only_a_folder_that_is_positively_an_older_install(self):
        """One row for each kind of folder TAXJSON_DIR can name that is
        no older install of taxjson: refused, exit 2, with the reason,
        and the folder identical after."""
        self.old_layout("v0.2.0")
        self.upgrade(ok=True)                       # (a converted machine)

        def thesis(d):
            (d / "venv" / "bin").mkdir(parents=True)
            (d / "venv" / "bin" / "tjs").write_text("#!/bin/sh\n")
            (d / "thesis.tex").write_text("mine\n")
            return "it is no git checkout with a .git folder of its own"

        def own_repository(d):
            thesis(d)
            self.git(d, "init", "-q")
            self.git(d, "add", "-A")
            self.git(d, "commit", "-q", "-m", "mine")
            self.git(d, "checkout", "-q", "--detach")
            return "it is not a checkout of this machine's taxjson repository"

        def development_clone(d):
            self.git(self.d, "clone", "-q", str(self.origin), str(d))
            (d / "venv" / "bin").mkdir(parents=True)
            (d / "venv" / "bin" / "tjs").write_text("#!/bin/sh\n")
            return "its checkout is on a branch"

        def the_older_installers_dev_channel(d):
            import shutil
            shutil.copytree(self.old, d, symlinks=True)
            self.git(d, "checkout", "-q", "main")
            return "its checkout is on a branch"

        def a_clone_with_another_programs_venv(d):
            development_clone(d)
            self.git(d, "checkout", "-q", "refs/tags/v0.2.0")
            return "its venv is not an install of this folder"

        def a_clone_without_a_tjs(d):
            self.git(self.d, "clone", "-q", str(self.origin), str(d))
            self.git(d, "checkout", "-q", "refs/tags/v0.2.0")
            (d / "venv").mkdir()
            return "its venv has no tjs"

        def unreadable_repository(d):
            import shutil
            shutil.copytree(self.old, d, symlinks=True)
            (d / ".git" / "HEAD").write_text("nonsense\n")
            return "git cannot read its repository"

        def a_folder_inside_a_checkout_with_an_empty_git(d):
            # (git, left to itself, would answer for the checkout above)
            self.git(self.d, "clone", "-q", str(self.origin), str(d.parent
                                                                  / "up"))
            self.git(d.parent / "up", "checkout", "-q", "refs/tags/v0.2.0")
            inner = d.parent / "up" / "mystuff"
            (inner / ".git").mkdir(parents=True)
            thesis(inner)
            d.symlink_to(inner)
            return "git cannot read its repository"

        rows = (thesis, own_repository, development_clone,
                a_folder_inside_a_checkout_with_an_empty_git,
                the_older_installers_dev_channel,
                a_clone_with_another_programs_venv, a_clone_without_a_tjs,
                unreadable_repository)
        for n, row in enumerate(rows):
            with self.subTest(row=row.__name__):
                d = self.d / f"named-{n}"
                d.mkdir()
                if row.__name__ not in ("thesis", "own_repository"):
                    d.rmdir()
                why = row(d)
                d = Path(os.path.realpath(d))
                before = snapshot(d)
                r = self.remove("--yes", TAXJSON_DIR=str(d))
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("is not taken for an older install of "
                              "taxjson: not removed", r.stderr)
                self.assertIn(f"Why: {why}", r.stderr)
                self.assertEqual(snapshot(d), before)
                # ... and `tjs versions` does not call it one either.
                said = [p for p in self.listed(
                    TAXJSON_DIR=str(d))["problems"] if str(d) in p]
                self.assertTrue(said and "is not taken for an older "
                                "install of taxjson" in said[0], said)
        # The places of the machine itself: the home folder, the folder
        # above the versions folder, the versions folder's own parent.
        (self.home / "venv" / "bin").mkdir(parents=True)
        (self.home / "venv" / "bin" / "tjs").write_text("#!/bin/sh\n")
        share = self.home / ".local" / "share"
        (share / "venv" / "bin").mkdir(parents=True)
        (share / "venv" / "bin" / "tjs").write_text("#!/bin/sh\n")
        for d, what in ((self.home, "the home folder"),
                        (share, "the versions folder")):
            with self.subTest(place=what):
                before = sorted(os.listdir(d))
                r = self.remove("--yes", TAXJSON_DIR=str(d))
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(f"Why: it is, or holds, {what}", r.stderr)
                self.assertEqual(sorted(os.listdir(d)), before)
        self.assertTrue(self.old.is_dir())
        # The development checkout TAXJSON_DEV_DIR names, left detached.
        clone = self.d / "dev-clone"
        import shutil
        shutil.copytree(self.old, clone, symlinks=True)
        rec = next((clone / "venv" / "lib").glob(
            "python*/site-packages/taxjson-*.dist-info/direct_url.json"))
        rec.write_text(rec.read_text().replace(str(self.old), str(clone)))
        self.assertIsNone(oi.not_one(clone, self.env()))
        r = self.remove("--yes", TAXJSON_DIR=str(clone),
                        TAXJSON_DEV_DIR=str(clone))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Why: it is, or holds, the development checkout",
                      r.stderr)
        self.assertTrue((clone / "venv" / "bin" / "tjs").is_file())

    def test_a_relative_taxjson_dir_is_refused_never_the_default_place(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        r = self.remove("--yes", TAXJSON_DIR="old-taxjson")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("TAXJSON_DIR=old-taxjson is not an absolute path",
                      r.stderr)
        self.assertTrue((old / "venv" / "bin" / "tjs").is_file())

    def test_the_answer_must_be_y_or_yes(self):
        from taxjson.cli import versions as cli
        import argparse
        import sys
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        args = argparse.Namespace(version=None, yes=False,
                                  older_install=True)
        for answer in ("yikes no", "ja", "", "n"):
            with self.subTest(answer=answer), \
                    mock.patch.dict(os.environ, self.env(), clear=True), \
                    mock.patch.object(sys, "stdin",
                                      mock.Mock(isatty=lambda: True)), \
                    mock.patch.object(cli, "_ask_logged", lambda q: answer), \
                    mock.patch.object(cli._out, "put", lambda *a, **k: None):
                with self.assertRaises(SystemExit):
                    cli.cmd_uninstall(args)
                self.assertTrue((old / "venv" / "bin" / "tjs").is_file())

    def test_a_folder_that_cannot_be_written_names_the_next_step(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        before = snapshot(old)
        old.chmod(0o555)
        try:
            with self.assertRaises(oi.vs.VersionsError) as e:
                oi.remove(old)
        finally:
            old.chmod(0o755)
        self.assertIn("could not be moved aside", e.exception.text)
        self.assertIn(f"chmod u+w {old} {old.parent}",
                      " ".join(e.exception.details))
        self.assertEqual(snapshot(old), before)

    def test_a_file_that_appears_after_the_page_was_shown(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        info = oi.look(old)
        (old / "written-while-asked.txt").write_text("mine\n")
        with self.assertRaises(oi.vs.VersionsError) as e:
            oi.remove(old, seen=info["paths"])
        self.assertIn("1 file(s) appeared in the older install after it was "
                      "shown: not removed", e.exception.text)
        self.assertIn("written-while-asked.txt", e.exception.details)
        # Put back whole, the mark taken out; nothing beside it.
        self.assertEqual((old / "written-while-asked.txt").read_text(),
                         "mine\n")
        self.assertFalse((old / oi.MARK).exists())
        self.assertEqual([n for n in os.listdir(old.parent)
                          if n.startswith(oi.ASIDE)], [])

    def test_a_release_named_with_it_and_neither(self):
        self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        self.refused(self.remove("v0.2.0", "--yes"),
                     "--older-install names no release: give it alone")
        r = self.run_tjs("uninstall")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("tjs uninstall --older-install", r.stderr)

    def test_a_folder_named_by_taxjson_dir(self):
        there = self.old_layout("v0.2.0", where=self.d / "elsewhere")
        self.upgrade(ok=True, TAXJSON_DIR=str(there))
        # Not named: none is found, and the line says how to name it.
        r = self.remove("--yes")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("TAXJSON_DIR=/its/folder tjs uninstall "
                      "--older-install", r.stderr)
        self.assertTrue(there.is_dir())
        r = self.remove("--yes", TAXJSON_DIR=str(there))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(there.exists())


class TestTheLookNeverHangsOrFails(_Upgrades):

    def test_a_git_call_that_never_ends_is_given_up(self):
        old = self.old_layout("v0.2.0")
        # A `git` that never answers, first on PATH; the limit is short
        # here, and the look ends with what it could not say.
        slow = self.d / "slow"
        slow.mkdir()
        (slow / "git").write_text(f"#!/bin/sh\nwhile [ -e '{self.hold}' ]; "
                                  "do sleep 0.05; done\n")
        (slow / "git").chmod(0o755)
        self.hold.write_text("")
        try:
            with mock.patch.dict(os.environ,
                                 {"PATH": f"{slow}:{os.environ['PATH']}"}), \
                    mock.patch.object(oi, "GIT_LIMIT", 0.2):
                info = oi.look(old)
        finally:
            self.hold.unlink()
        self.assertIn("git could not say", "\n".join(info["found"]
                                                     + info["notes"]))
        self.assertGreater(info["files"], 5)

    def test_a_folder_that_cannot_be_read_is_said(self):
        if os.geteuid() == 0:
            self.skipTest("a folder's mode does not stop uid 0")
        old = self.old_layout("v0.2.0")
        closed = old / "closed"
        closed.mkdir()
        closed.chmod(0)
        try:
            info = oi.look(old)
        finally:
            closed.chmod(0o755)
        self.assertIn("could not be read: closed", info["notes"])
        page = oi.said(info)
        self.assertIn("  Not looked at (1):", page)
        self.assertIn("    could not be read: closed", page)
        self.assertIsInstance(Path(info["dir"]), Path)
