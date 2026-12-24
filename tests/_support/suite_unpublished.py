"""Shared test helpers: the files the publisher leaves out of the public
repo (publish.toml's `exclude`: publish.toml itself, .github/dependabot.yml,
backlog.md; and its `values`, the private-values provider
scripts/private-values), which the public repo's tests.yml run has none of
(backlog TJ-5869, TJ-5881). A test reaches such a file only through
`unpublished_text` (its text) or `unpublished_path` (a file to run), which
skip it, as a held skip, where the file is absent: the dev repo's run still
holds the rule, the public repo's passes. Their names are written here alone
(UNPUBLISHED), and a test names one by its constant:
tests/features/repo_checks/test_unpublished_files_read_through_one_helper.py
fails on any string literal elsewhere in tests/ that is such a name or ends
in one (after `/`, `:` or a space), but the lines ALLOWED lists, and holds
UNPUBLISHED to `publish_toml_names`: publish.toml's `exclude` and `values`,
read from publish.toml where the checkout has it.
"""
import tomllib

import _paths

PUBLISH_TOML = "publish.toml"
DEPENDABOT_YML = ".github/dependabot.yml"
BACKLOG_MD = "backlog.md"
PRIVATE_VALUES = "scripts/private-values"
UNPUBLISHED = (PUBLISH_TOML, DEPENDABOT_YML, BACKLOG_MD, PRIVATE_VALUES)

# {(test file, the literal): (how many times it is written there, why it
# reads no file of the checkout)}. A literal written more or fewer times
# than its count fails the scan, and so does a line here none matches.
ALLOWED = {
    ("tests/_support/release_repo.py", "publish.toml"):
        (1, "public_remote writes a sandbox clone's own publish.toml (the public repo's address), "
            "never the checkout's"),
    ("tests/_support/release_repo.py", "/publish.toml"):
        (1, "public_remote keeps that sandbox file out of the sandbox clone's commits "
            "(.git/info/exclude)"),
    ("tests/_support/suite_troubleshooting_pages.py", "backlog.md"):
        (1, "a name compared, no file read: `tracked` leaves backlog.md out of the files whose "
            "links it checks"),
    ("tests/features/install/test_release_promote_and_secret_safeguards.py", "publish.toml"):
        (2, "the pre-push hook's sandbox repo (self.repo): its own publish.toml written and "
            "deleted, never the checkout's"),
}


def unpublished_path(case, rel):
    """The path of `rel` (one of UNPUBLISHED) in this checkout, or `case`
    skipped where the checkout lacks it (the public repo's)."""
    if rel not in UNPUBLISHED:
        raise ValueError(f"{rel} is not a file the publisher leaves out (publish.toml's exclude or "
                         "values: UNPUBLISHED): read it as any other file")
    path = _paths.REPO / rel
    if not path.is_file():
        case.skipTest("not published (publish.toml exclude or values)")
    return path


def unpublished_text(case, rel):
    """The text of `rel` (one of UNPUBLISHED), or `case` skipped where this
    checkout lacks it (the public repo's)."""
    return unpublished_path(case, rel).read_text(encoding="utf-8")


def publish_toml_names(case):
    """The files publish.toml says the publisher leaves out, read from it:
    its `exclude`, then its `values` path (when it names one); `case`
    skipped where the checkout has no publish.toml (the public repo's)."""
    toml = tomllib.loads(unpublished_text(case, PUBLISH_TOML))
    return tuple(toml.get("exclude", ())) + ((toml["values"],) if "values" in toml else ())
