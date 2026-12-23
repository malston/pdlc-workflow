# Development

The code uses only the Python standard library, 3.11 or later (`tomllib`).

```sh
python3 -m unittest discover -v tests   # the suite; CI runs it on Python 3.11 and 3.14
claude plugin validate .                # plugin manifests and hooks.json; CI runs it too
```

Tests use temp folders and never touch `~/.config/pdlc` or `~/.claude`. `tests/test_forbidden_words.py` fails when a tracked file holds a forbidden name; the list is stored as keyed hashes in `lib/forbidden-words.hmac`, which `bin/wf-names` uses too. The key is not in the repo; the test reads it from `PDLC_FORBIDDEN_WORDS_KEY` and skips the repo scan when it is unset. In CI it fails instead, except for a pull request from a fork, which GitHub gives no secrets: there the scan is skipped with a warning, and the owner scans the pull request before merging it.

[`AGENTS.md`](../AGENTS.md) has the working rules for coding agents in this repo, including how each change lands.
