"""Files planted as `tjs run` leaves them, for the `tjs clean` tests: a
stage's output with its record (lib/records), the hash of the bytes the run
wrote, as a run that completed records it (pipeline/freshness: the output's
hash with what it was built from) or as a run's note of what its stage wrote.
`tjs clean` removes a stage's output only when its record holds the bytes
there now (lib/records `vouched`, backlog TJ-4973). All data synthetic."""
import json
import os
import stat
from pathlib import Path
from typing import Dict, Tuple, Union

from taxjson.lib import records as R


def plant(p: Path, text: str = "synthetic\n") -> Path:
    """`p` written with `text`, its folder made."""
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def written(p: Path, text: str = "synthetic\n", *, pending: bool = False) -> Path:
    """`p` written with `text` and its record holding the hash of those
    bytes: as the output of a run that completed (`out`), or (`pending`)
    as what a run's stage wrote before that run stopped
    (pipeline/freshness `record_written`)."""
    plant(p, text)
    h = R.sha256_file(p)
    R.write_record(p, {R.PENDING: h} if pending else
                   {"out": h, "inputs": {}, "config": None, "code": "synthetic"})
    return p


def as_an_older_work(root: Path) -> None:
    """work/.deps/ as an older taxjson left it: no note of a file its stages
    recorded nothing of, no list of what it wrote (lib/records LIST_FILE,
    TJ-6240)."""
    (root / "work" / R.LIST_FILE).unlink(missing_ok=True)
    for rp in (root / "work/.deps").rglob("*.json"):
        doc = json.loads(rp.read_text(encoding="utf-8"))
        if set(doc) <= {"format", R.PENDING}:
            rp.unlink()


def exported(folder: Path, year: int, copies: Dict[str, str]) -> Path:
    """The export of `year`'s run in `folder` as `tjs run` leaves it: each
    copy of `copies` ({name: text}) and the export's record naming them
    with the hash of each (pipeline/run `_write_exports`; `tjs clean`
    removes a copy only while it holds those bytes, TJ-6186)."""
    import hashlib
    from taxjson.lib import project_layout as PL
    digests = {}
    for name, text in copies.items():
        digests[name] = hashlib.sha256(plant(folder / name, text).read_bytes()).hexdigest()
    plant(folder / PL.EXPORTS_MANIFEST, json.dumps(
        {"schema_version": 1, "year": year, "files": sorted(copies),
         PL.EXPORTS_DIGESTS: digests}, indent=2, sort_keys=True) + "\n")
    return folder


def files(root: Path) -> Dict[str, Union[bytes, Tuple[str, ...]]]:
    """Every entry under `root` (no link followed), by its path from it: a
    file's bytes, a link's target, a folder, a pipe; not the command logs (a
    project's or a year's logs/: each command writes its own)."""
    found: Dict[str, Union[bytes, Tuple[str, ...]]] = {}
    for d, ds, fs in os.walk(root):
        for n in ds + fs:
            p = Path(d) / n
            rel = p.relative_to(root).as_posix()
            parts = rel.split("/")
            if parts[0] == "logs" or parts[1:2] == ["logs"]:
                continue
            mode = os.lstat(p).st_mode
            if stat.S_ISLNK(mode):
                found[rel] = ("link", os.readlink(p))
            elif stat.S_ISDIR(mode):
                found[rel] = ("dir",)
            elif not stat.S_ISREG(mode):
                found[rel] = ("special",)     # (a pipe: never opened)
            else:
                try:
                    found[rel] = p.read_bytes()
                except OSError:
                    found[rel] = ("unreadable",)
    return found
