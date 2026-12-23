"""Keeps the list of forbidden words and scans this repo for them. The scanner
itself, and what it catches and misses, is in lib/pdlc_names.py. The key
comes from PDLC_FORBIDDEN_WORDS_KEY. This is a backstop for accidental
leaks: check-names stays the main gate for names.

To add a word or pair, print its hashes with the key set and append them
to lib/forbidden-words.hmac:
    python3 tests/forbidden_words.py "word" "first last"
`--check` prints the list's check line, the keyed hash of CHECK_TEXT, which
lets the repo test tell a wrong key from a clean repo.
`--scan COMMIT` checks the files of a commit in this repo, such as a fetched
PR from a fork, against this checkout's list. The commit is never checked out
and none of its code runs.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from pdlc_names import CHECK_TEXT, KEY_VARIABLE, LIST_FILE, decode, digest, hashes_for, key_matches, load_key, load_list, scan_text  # noqa: E402


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *args], capture_output=True, check=True).stdout


def staged(repo: Path) -> list[bytes]:
    """`<mode> <hash> <stage>\\t<path>` for each file in the index."""
    return list(filter(None, _git(repo, "ls-files", "--stage", "-z").split(b"\0")))


def committed(repo: Path, commit: str) -> list[bytes]:
    """The same for each file of `commit`, read without checking it out. Uses
    the plain listing, since git quotes unusual names in a --format one."""
    listing = _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit)
    return [re.sub(rb"^(\d+) \w+ (\w+)", rb"\1 \2 0", entry) for entry in listing.split(b"\0") if entry]


def scan_repo(repo: Path, hashes: set[str], key: bytes, entries: list[bytes] | None = None) -> list[str]:
    """Hits in `entries`, or in what is staged in `repo`, as "<path>:<line>"
    for file content and "<path>:path" for a file or folder name. Reads the
    index, not the working copy, so a local run checks exactly what the next
    commit holds."""
    flagged = []
    for entry in staged(repo) if entries is None else entries:
        info, _, raw_name = entry.partition(b"\t")
        mode, blob, _stage = info.split()
        path = raw_name.decode("utf-8", errors="replace")
        name = path.encode("unicode_escape").decode("ascii")  # safe to print
        if scan_text(path, hashes, key):
            flagged.append(f"{name}:path")
        if mode == b"160000":  # a submodule: no blob to read
            continue
        text = decode(_git(repo, "cat-file", "blob", blob.decode()))
        flagged += [f"{name}:{line}" for line in scan_text(text, hashes, key)]
    return flagged


def report(flagged: list[str]) -> str:
    """A failure message for scan_repo's hits that is safe to show anyone:
    content hits as <path>:<line>, but a path that holds a word, and every
    hit inside it, only counted."""
    named = {hit[: -len(":path")] for hit in flagged if hit.endswith(":path")}
    shown = [hit for hit in flagged if hit.rpartition(":")[0] not in named]
    hidden = len(flagged) - len(shown)
    parts = [", ".join(shown)] if shown else []
    if hidden:
        parts.append(f"{hidden} in or under a path that holds a word (not printed)")
    return f"forbidden-word hits ({len(flagged)}): " + "; ".join(parts)


def check_repo(repo: Path, list_path: Path, key: bytes, entries: list[bytes] | None = None) -> str | None:
    """None when `repo` is clean, otherwise a message safe to show anyone. A
    key the list was not made with is refused, since every hash would miss
    and a dirty repo would pass."""
    check, hashes = load_list(list_path)
    if not key_matches(check, key):
        return f"{KEY_VARIABLE} is not the key {list_path.name} was made with"
    flagged = scan_repo(repo, hashes, key, entries)
    return report(flagged) if flagged else None


def scan_commit(args: list[str], key: bytes) -> int:
    """Scan one commit of the repo this script is in, and print the result."""
    tests = Path(__file__).resolve().parent
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        del os.environ[name]  # GIT_DIR, say, would point git at another repo
    try:
        [name] = args
        commit = _git(tests.parent, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}").decode().strip()
        entries = committed(tests.parent, commit)
        files = sum(not entry.startswith(b"160000 ") for entry in entries)  # a submodule is not read
        if not files:
            raise ValueError("no files")
    except (ValueError, subprocess.CalledProcessError):
        print("forbidden_words.py: --scan needs one commit that holds files", file=sys.stderr)
        return 1
    try:
        problem = check_repo(tests.parent, LIST_FILE, key, entries)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        problem = f"forbidden_words.py: cannot scan {commit}: {error}"
    if problem:
        print(problem, file=sys.stderr)
        return 1
    print(f"no forbidden words in the {files} files of {commit}")
    return 0


def main(args: list[str]) -> int:
    try:
        key = load_key(os.environ)
    except ValueError as error:
        print(f"forbidden_words.py: {error}", file=sys.stderr)
        return 1
    if key is None:
        print(f"forbidden_words.py: set {KEY_VARIABLE} to the list's key first", file=sys.stderr)
        return 1
    if args == ["--check"]:
        print(f"check {digest(CHECK_TEXT, key)}")
        return 0
    if args[:1] == ["--scan"]:
        return scan_commit(args[1:], key)
    if any(arg.startswith("-") for arg in args):
        print("forbidden_words.py: usage: --check, --scan COMMIT, or the words to hash", file=sys.stderr)
        return 1
    for line in sorted(hashes_for(args, key)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
