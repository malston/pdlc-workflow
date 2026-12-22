"""Scanner for tests/test_forbidden_words.py: finds lines holding a word or
word pair whose keyed hash (HMAC-SHA256) is in the forbidden list, without
printing it. The key is not in the repo; it comes from
PDLC_FORBIDDEN_WORDS_KEY (64 hex characters), so nobody without it can
confirm a guessed word by hashing it.

What it catches: the word in any case, wrapped in punctuation, inside a path,
inside camelCase (ZorblaxClient), with letters and digits joined (zorblax2),
a two-word name spaced, hyphen-joined, camelCased, split across lines, or run
together (quintorvale, when the list was built with hashes_for), and NFKC
compatibility forms (fullwidth letters), an all-caps run into lowercase
(ZORBLAXclient), or a word broken by any Unicode format character (zero-width
spaces and joiners, direction marks, soft hyphens).

What it does not catch: plurals and other partial words (zorblaxes), deliberate
misspellings, accented letters and look-alike letters from other scripts, and
encoded text (URL-encoding, base64, compressed files), and UTF-16 files
with no byte-order mark. This is a backstop for
accidental leaks. check-names stays the main gate for names.

To add a word or pair, print its hashes with the key set and append them
to tests/forbidden-words.hmac:
    python3 tests/forbidden_words.py "word" "first last"
`--check` prints the list's check line, the keyed hash of CHECK_TEXT, which
lets the repo test tell a wrong key from a clean repo.
`--scan COMMIT` checks the files of a commit in this repo, such as a fetched
PR from a fork, against this checkout's list. The commit is never checked out
and none of its code runs.
"""

import hashlib
import hmac
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

RAW_TOKEN = re.compile(r"[A-Za-z0-9]+")
PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
HEX = re.compile(r"[0-9a-f]{64}")
CAPS_RUN = re.compile(r"[A-Z]{2,}")
KEY_VARIABLE = "PDLC_FORBIDDEN_WORDS_KEY"
CHECK_TEXT = "pdlc forbidden-words key check"


def load_key(environ) -> bytes | None:
    """The key from KEY_VARIABLE in `environ`, or None when it is unset or empty."""
    value = environ.get(KEY_VARIABLE, "").strip()
    if not value:
        return None
    if not HEX.fullmatch(value):
        raise ValueError(f"{KEY_VARIABLE} must be 64 lowercase hex characters (32 bytes)")
    return bytes.fromhex(value)


def digest(text: str, key: bytes) -> str:
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def key_matches(check: str, key: bytes) -> bool:
    return hmac.compare_digest(check, digest(CHECK_TEXT, key))


def load_list(path: Path) -> tuple[str, set[str]]:
    """(check, hashes) from a file holding one `check <hex>` line and one hex
    hash per line after it; '#' starts a comment."""
    check, hashes = None, set()
    for number, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("check "):
            if check is not None or not HEX.fullmatch(line[6:]):
                raise ValueError(f"{path} line {number}: expected one `check <64 hex characters>` line")
            check = line[6:]
            continue
        if not HEX.fullmatch(line):
            raise ValueError(f"{path} line {number}: expected a 64-character hex hash")
        hashes.add(line)
    if check is None:
        raise ValueError(f"{path}: no check line; add the output of `forbidden_words.py --check`")
    return check, hashes


def hashes_for(names: list[str], key: bytes) -> set[str]:
    """The hashes to store for each name: a word, or a pair spaced and run together."""
    hashes = set()
    for name in names:
        words = name.lower().split()
        if len(words) not in (1, 2):
            raise ValueError(f"expected one or two words, got {len(words)}")
        hashes.add(digest(" ".join(words), key))
        if len(words) == 2:
            hashes.add(digest("".join(words), key))
    return hashes


def scan_text(text: str, hashes: set[str], key: bytes) -> list[int]:
    """Line numbers where a token, a camelCase or letter/digit part of one, or
    two adjacent parts hash into `hashes`. A pair split across lines is
    reported on its second line."""
    # Format characters (category Cf: zero-width, direction marks, soft hyphen)
    # are invisible, so a word broken by one reads as whole.
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    flagged = []
    previous = None
    for number, line in enumerate(text.splitlines(), start=1):
        for raw in RAW_TOKEN.findall(line):
            parts = [p.lower() for p in PART.findall(raw)]
            # A caps run is checked whole because PART splits ZORBLAXclient wrongly.
            hit = any(digest(word.lower(), key) in hashes for word in [raw, *CAPS_RUN.findall(raw)])
            for part in parts:
                hit = hit or digest(part, key) in hashes or (previous is not None and digest(f"{previous} {part}", key) in hashes)
                previous = part
            if hit and (not flagged or flagged[-1] != number):
                flagged.append(number)
    return flagged


def decode(data: bytes) -> str:
    """Text from any file: UTF-16 when it starts with a UTF-16 byte-order mark,
    otherwise UTF-8 with bad bytes replaced, so no file is skipped. Every
    ASCII word survives the replacement."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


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
        problem = check_repo(tests.parent, tests / "forbidden-words.hmac", key, entries)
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
