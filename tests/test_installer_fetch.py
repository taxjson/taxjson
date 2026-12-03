"""The installer builds taxjson-fetch into a copy by default (owner
request).

taxjson-fetch stays its own package (an entry-point plugin with its own
dependencies) in the same release; install.sh puts it into the copy's
environment unless --without-fetch / TAXJSON_WITH_FETCH=0 says not to.
The opt-out is remembered in ~/.config/taxjson/fetch like the channel,
so the copies an upgrade builds later are without it; --with-fetch /
TAXJSON_WITH_FETCH=1 (still accepted: old command lines and the
taxjson.com shim pass them) builds it in again. The choice is made when
a copy is built: a copy that is installed is never changed. A stub
python records every pip call; git remotes are local temporary
repositories.
"""

import unittest

from _support.release_channel_repos import REPO, _Installer


class TestInstallerFetch(_Installer):
    def setUp(self):
        super().setUp()
        # v0.4.0, v0.5.0 and v0.6.0 carry packages/taxjson-fetch;
        # v0.1.0-v0.3.0 predate it.
        pkg = self.dev / "packages" / "taxjson-fetch"
        pkg.mkdir(parents=True)
        (pkg / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        for tag in ("v0.4.0", "v0.5.0", "v0.6.0"):
            (self.dev / "f.txt").write_text(f"{tag}\n")
            self.git(self.dev, "add", "-A")
            self.git(self.dev, "commit", "-q", "-m", tag)
            self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        self.fetchfile = self.home / ".config" / "taxjson" / "fetch"

    def install(self, *args, ok=True, **env):
        self.piplog.write_text("")
        return super().install(*args, ok=ok, **env)

    def pip(self):
        return self.piplog.read_text().splitlines()

    def fetch_installs(self):
        """This run's pip installs of the plugin (one per copy built
        with it)."""
        return [c for c in self.pip()
                if " install " in c and "packages/taxjson-fetch" in c]

    def test_installed_by_default(self):
        r = self.install("--version", "v0.4.0")
        self.assertEqual(len(self.fetch_installs()), 1, self.pip())
        self.assertIn(f"-e {self.copy('v0.4.0')}/packages/taxjson-fetch",
                      self.fetch_installs()[0])
        self.assertIn("taxjson-fetch installed:", r.stdout)
        self.assertNotIn("--with-fetch", r.stdout)
        self.assertFalse(self.fetchfile.exists(), "nothing to remember")
        # A plain re-run finds the copy installed: nothing is installed
        # into it again. The copy an upgrade builds has the plugin too.
        self.install("--version", "v0.4.0")
        self.assertEqual(self.pip(), [])
        self.install("--version", "v0.5.0")
        self.assertEqual(len(self.fetch_installs()), 1)

    def test_with_fetch_is_still_accepted(self):
        for tag, args, env in (("v0.4.0", ("--with-fetch",), {}),
                               ("v0.5.0", (), {"TAXJSON_WITH_FETCH": "1"})):
            with self.subTest(args=args, env=env):
                self.install("--version", tag, *args, **env)
                self.assertEqual(len(self.fetch_installs()), 1)
                # (asked for: remembered, the wish for every copy)
                self.assertEqual(self.fetchfile.read_text(), "on\n")

    def test_without_fetch_skips_it_and_is_remembered(self):
        for tag, nxt, args, env in (
                ("v0.4.0", "v0.5.0", ("--without-fetch",), {}),
                ("v0.5.0", "v0.6.0", (), {"TAXJSON_WITH_FETCH": "0"})):
            with self.subTest(args=args, env=env):
                self.tearDown()
                self.setUp()
                r = self.install("--version", tag, *args, **env)
                self.assertEqual(self.fetch_installs(), [], self.pip())
                self.assertIn("taxjson-fetch left out", r.stdout)
                self.assertIn("auto-fetch is left out", r.stdout)
                self.assertEqual(self.fetchfile.read_text().strip(), "off")
                # The copy an upgrade builds later is without it too.
                self.install("--version", nxt)
                self.assertEqual(self.fetch_installs(), [])
                self.assertTrue(self.pip(), "a copy was built")

    def test_the_choice_is_of_the_copies_built_after_never_of_one_installed(
            self):
        self.install("--version", "v0.4.0")
        self.assertEqual(len(self.fetch_installs()), 1)
        # Opting out with the copy installed: said, the copy is left as
        # it is (no pip run at all), the choice remembered.
        r = self.install("--version", "v0.4.0", "--without-fetch")
        self.assertIn("NOTE: v0.4.0 is installed and keeps what it was built "
                      "with:\n         extras fx; taxjson-fetch in;", r.stdout)
        self.assertIn("tjs install v0.4.0 --rebuild", r.stdout)
        self.assertEqual(self.pip(), [])
        self.assertEqual(self.fetchfile.read_text().strip(), "off")
        self.install("--version", "v0.5.0")
        self.assertEqual(self.fetch_installs(), [])
        # --with-fetch replaces the opt-out: the next copy has the plugin,
        # though the default it follows was built without.
        self.install("--version", "v0.5.0", "--with-fetch")
        self.assertEqual(self.fetchfile.read_text(), "on\n")
        self.assertEqual(self.pip(), [])
        self.install("--version", "v0.6.0")
        self.assertEqual(len(self.fetch_installs()), 1)

    def test_flag_beats_environment_beats_memory(self):
        self.install("--version", "v0.4.0", "--without-fetch",
                     TAXJSON_WITH_FETCH="1")
        self.assertEqual(self.fetch_installs(), [])
        self.install("--version", "v0.5.0", TAXJSON_WITH_FETCH="1")
        self.assertEqual(len(self.fetch_installs()), 1)

    def test_a_release_before_the_split_keeps_the_note(self):
        r = self.install("--version", "v0.2.0")
        self.assertEqual(self.fetch_installs(), [])
        self.assertIn("predates the taxjson-fetch split", r.stdout)
        self.assertNotIn("left out", r.stdout)

    def test_bad_value_and_dry_run(self):
        r = self.install(TAXJSON_WITH_FETCH="yes", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("use 1", r.stderr)
        self.assertFalse(self.versions.exists(), "refused before reading")
        self.install("--without-fetch", TAXJSON_DRY_RUN="1")
        self.assertFalse(self.fetchfile.exists(), "a dry run remembers nothing")

    def test_usage(self):
        r = self.install("--help")
        self.assertIn("--without-fetch", r.stdout)
        self.assertIn("--with-fetch", r.stdout)
        self.assertIn("installed by default", r.stdout)
        r = self.install("--fetch", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--without-fetch", r.stderr)

    def test_a_copy_is_built_whole_with_no_notice_of_a_plugin_added(self):
        # Every copy is built from nothing: there is no install that an
        # upgrade adds the plugin to, and nothing to announce.
        for args in (("--version", "v0.4.0", "--without-fetch"),
                     ("--version", "v0.5.0", "--with-fetch"),
                     ("--version", "v0.6.0")):
            r = self.install(*args)
            self.assertNotIn("adding taxjson-fetch", r.stdout)

    def test_the_plugin_installs_without_resolving_dependencies(self):
        self.install("--version", "v0.4.0")
        self.assertIn("--no-deps", self.fetch_installs()[0])
        dev = (REPO / "scripts" / "dev-setup.sh").read_text()
        self.assertIn("pip install --no-deps -e packages/taxjson-fetch", dev)

    def test_remembered_value_spellings(self):
        for text, want in (("off\n", False), (" OFF \n", False),
                           ("no", False), ("False\n", False), ("0\n", False),
                           ("on\n", True), ("YES", True), (" true\n", True),
                           ("1", True)):
            with self.subTest(text=text):
                self.tearDown()
                self.setUp()
                self.fetchfile.parent.mkdir(parents=True, exist_ok=True)
                self.fetchfile.write_text(text)
                r = self.install("--version", "v0.4.0")
                self.assertEqual(bool(self.fetch_installs()), want, r.stdout)
                self.assertNotIn("warning", r.stderr)
        self.fetchfile.write_text("maybe\n")
        r = self.install("--version", "v0.5.0")
        self.assertEqual(len(self.fetch_installs()), 1)
        self.assertIn(f"warning: {self.fetchfile} should say off", r.stderr)
        self.assertIn("installed, the default", r.stderr)

    def test_a_directory_at_the_remembered_paths(self):
        self.fetchfile.mkdir(parents=True)
        # --without-fetch cannot be remembered: refused before reading.
        r = self.install("--version", "v0.4.0", "--without-fetch", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn(f"{self.fetchfile} is a directory", r.stderr)
        self.assertFalse(self.versions.exists(), "refused before reading")
        # Otherwise: reported, ignored, and the install completes.
        chan = self.fetchfile.parent / "channel"
        chan.mkdir()
        r = self.install("--version", "v0.4.0")
        self.assertIn(f"warning: {self.fetchfile} is a directory", r.stderr)
        self.assertIn(f"warning: {chan} is a directory", r.stderr)
        self.assertEqual(len(self.fetch_installs()), 1)
        self.assertTrue(self.fetchfile.is_dir() and chan.is_dir())
        r = self.install("--with-fetch")
        self.assertTrue(self.fetchfile.is_dir())

    def test_remembered_files_are_private_and_never_written_through(self):
        victims = self.d / "victims"
        victims.mkdir()
        cfg = self.fetchfile.parent
        cfg.parent.mkdir(parents=True)
        self.install("--channel", "latest", "--without-fetch")
        self.assertEqual(oct(cfg.stat().st_mode & 0o777), oct(0o700))
        for f in (self.fetchfile, cfg / "channel"):
            self.assertEqual(oct(f.stat().st_mode & 0o777), oct(0o600), f)
        # A symlink planted at either file is replaced, not followed.
        # (A link is still read: the victim reads as a valid value.)
        for name, text in (("fetch", "on\n"), ("channel", "beta\n")):
            v = victims / name
            v.write_text(text)
            (cfg / name).unlink()
            (cfg / name).symlink_to(v)
        self.install("--channel", "latest", "--without-fetch")
        for name, text in (("fetch", "on\n"), ("channel", "beta\n")):
            self.assertEqual((victims / name).read_text(), text)
            self.assertFalse((cfg / name).is_symlink(), name)
            self.assertEqual(oct((cfg / name).stat().st_mode & 0o777),
                             oct(0o600))
        self.assertEqual(self.fetchfile.read_text(), "off\n")
        self.assertEqual((cfg / "channel").read_text(), "latest\n")
        # A symlink to a directory is replaced too (mv never moves into it).
        (cfg / "fetch").unlink()
        (cfg / "fetch").symlink_to(victims)
        self.install("--without-fetch")
        self.assertEqual(sorted(p.name for p in victims.iterdir()),
                         ["channel", "fetch"])
        self.assertEqual(self.fetchfile.read_text(), "off\n")
        self.assertEqual([p.name for p in cfg.iterdir()
                          if p.name.startswith(".")], [], "no temp left")


if __name__ == "__main__":
    unittest.main()
