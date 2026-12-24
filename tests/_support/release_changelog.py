"""Shared test helpers: CHANGELOG.md's release headings, read one way by every test that reads them (a "## vX.Y.Z (cancelled)" section is no release's), and the record scripts/release.sh --cancel leaves, made on a copy.

Shared from: test_json_contract, test_knowledge_pack, test_pack_pages_and_changelog_drift, test_docs_agree_with_the_code, test_install_hints_never_name_pypi
"""
import re
import subprocess

import _paths

# A release's heading, "## vX.Y.Z (date)" (group 1: the release). Never the
# heading `scripts/release.sh vX.Y.Z --cancel` leaves, "## vX.Y.Z
# (cancelled)": it stands under "## Unreleased", above the newest release, and
# read as a release it is the newest, a version whose tag is gone (backlog
# TJ-5830: the JSON contract's check then failed the cancel's own landing).
RELEASE = re.compile(r"^## (v\d+\.\d+\.\d+)\b(?! \(cancelled\)$)", re.M)
_CANCELLED = re.compile(r"v\d+\.\d+\.\d+ \(cancelled\)\Z")


def releases(text):
    """The releases a CHANGELOG.md text has a section of, in the file's
    order (the newest first)."""
    return RELEASE.findall(text)


def sections(text):
    """[(name, text)] of a CHANGELOG.md text's "## " sections, each text
    from its heading's name to the next "## " line: "Unreleased" and each
    release's ("vX.Y.Z"), a cancelled version's left out."""
    parts = re.split(r"^## ", text, flags=re.M)[1:]
    return [(p.split(None, 1)[0], p) for p in parts
            if not _CANCELLED.match(p.split("\n", 1)[0])]


def unreleased(text):
    """A CHANGELOG.md text up to its first release's heading (the whole
    text with none): "## Unreleased" and a cancelled section under it."""
    m = RELEASE.search(text)
    return text[:m.start()] if m else text


def section(text, tag):
    """Release `tag`'s section of a CHANGELOG.md text, from its heading to
    the next "## " line; None when it has none (a cancelled one is none)."""
    m = re.search(rf"^## {re.escape(tag)}(?: |$)(?! ?\(cancelled\)$)", text, re.M)
    if m is None:
        return None
    end = text.find("\n## ", m.start() + 1)
    return text[m.start():end if end != -1 else len(text)]


def _notes_awk():
    """scripts/release.sh's NOTES_AWK, as the script runs it."""
    sh = (_paths.REPO / "scripts" / "release.sh").read_text(encoding="utf-8")
    return re.search(r'^NOTES_AWK="\$\(cat <<\'AWK\'\n(.*?)^AWK\n\)"$', sh, re.M | re.S).group(1)


def cancelled_copy(text, tag=None, date="2026-12-08"):
    """A CHANGELOG.md text as `scripts/release.sh TAG --cancel` leaves it
    when TAG was prepared on top of `text`: the prepare's heading ("##
    Unreleased" renamed "## TAG (date)", a fresh "## Unreleased" above),
    then the cancel's own merge (NOTES_AWK, mode cancel): the notes back
    under "## Unreleased", "## TAG (cancelled)" above the release before.
    TAG: the patch after `text`'s newest release."""
    if tag is None:
        newest = releases(text)[0]
        tag = f"{newest.rsplit('.', 1)[0]}.{int(newest.rsplit('.', 1)[1]) + 1}"
    lines = re.sub(r"^## Unreleased.*$", f"## {tag} ({date})", text, count=1, flags=re.M).split("\n")
    prepared = "\n".join(["# Changelog", "", "## Unreleased", ""] + lines[1:])
    r = subprocess.run(["awk", "-v", f"tag={tag}", "-v", "mode=cancel", _notes_awk()],
                       input=prepared, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(f"NOTES_AWK cancel refused the copy (exit {r.returncode}): {r.stderr}")
    return r.stdout
