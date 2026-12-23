"""Finds lines holding a word or word pair whose keyed hash (HMAC-SHA256) is in
lib/forbidden-words.hmac, without printing it. bin/wf-names and
tests/forbidden_words.py use it. The key is not in the repo, so nobody
without it can confirm a guessed word by hashing it.

What it catches: the word in any case, wrapped in punctuation, inside a path,
inside camelCase (ZorblaxClient), with letters and digits joined (zorblax2),
a two-word name spaced, hyphen-joined, camelCased, split across lines, or run
together (quintorvale, when the list was built with hashes_for), and NFKC
compatibility forms (fullwidth letters), an all-caps run into lowercase
(ZORBLAXclient), or a word broken by any Unicode format character (zero-width
spaces and joiners, direction marks, soft hyphens).

What it does not catch: plurals and other partial words (zorblaxes), deliberate
misspellings, accented letters and look-alike letters from other scripts, and
encoded text (URL-encoding, base64, compressed files), UTF-32 files, and
UTF-16 files with no byte-order mark. This is a backstop for accidental leaks.
"""

import hashlib
import hmac
import re
import unicodedata
from pathlib import Path

RAW_TOKEN = re.compile(r"[A-Za-z0-9]+")
PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
HEX = re.compile(r"[0-9a-f]{64}")
CAPS_RUN = re.compile(r"[A-Z]{2,}")
KEY_VARIABLE = "PDLC_FORBIDDEN_WORDS_KEY"
CHECK_TEXT = "pdlc forbidden-words key check"
LIST_FILE = Path(__file__).resolve().parent / "forbidden-words.hmac"


def parse_key(text: str, source: str) -> bytes | None:
    """The key written in `text`, or None when it is empty. `source` names it in errors."""
    value = text.strip()
    if not value:
        return None
    if not HEX.fullmatch(value):
        raise ValueError(f"{source} must be 64 lowercase hex characters (32 bytes)")
    return bytes.fromhex(value)


def load_key(environ) -> bytes | None:
    """The key from KEY_VARIABLE in `environ`, or None when it is unset or empty."""
    return parse_key(environ.get(KEY_VARIABLE, ""), KEY_VARIABLE)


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
