# Development

The code uses only the Python standard library, 3.11 or later (`tomllib`).

```sh
python3 -m unittest discover -v tests   # the suite; CI runs it on Python 3.11 and 3.14
claude plugin validate .                # plugin manifests and hooks.json; CI runs it too
```

Tests use temp folders and never touch `~/.config/pdlc` or `~/.claude`. `tests/test_forbidden_words.py` fails when a tracked file holds a forbidden name; the list is stored as keyed hashes in `lib/forbidden-words.hmac`, which `bin/wf-names` uses too. The key is not in the repo; the test reads it from `PDLC_FORBIDDEN_WORDS_KEY` and skips the repo scan when it is unset. In CI it fails instead, except for a pull request from a fork, which GitHub gives no secrets: there the scan is skipped with a warning, and the owner scans the pull request before merging it.

## Run the scripts for real

The suite uses a fake `rex`, `beads` and `claude-kit`. The [verify skill](../.claude/skills/verify/SKILL.md) runs every script and hook with the real ones, in about 15 seconds:

```sh
python3 .claude/skills/verify/verify.py             # run everything, check it and clean up
python3 .claude/skills/verify/verify.py --verbose   # show every command and its output
python3 .claude/skills/verify/verify.py --keep      # keep the temp folder, to try a change there
```

It needs [Rex](https://www.superlogical.com/rex), beads (the `beads` command), [`claude-kit`](https://github.com/malston/claude-kit), `claude` and `git` on PATH, and Python 3.11 or later as `python3`. It was tried on macOS with Rex 1.0.1 and beads 1.4.0. When one of them is missing, it runs what it can, names the rest and exits 2. CI does not run it.

It works in a temp folder with its own home folder and Rex server, so it does not touch your profiles, settings, sessions or task list. It starts no Claude session and costs nothing. Claude Code runs the skill by itself before a commit that changes more than docs or tests (code.claude.com/docs/en/skills.md).

`tests/test_verify_skill.py` fails when a script in `bin/` or a hook in `hooks/` is missing from the skill. So a new one needs a check in `verify.py`, or a line under "Not covered" in `SKILL.md`.

## Rules for agents

[`AGENTS.md`](../AGENTS.md) has the working rules for coding agents in this repo, including how each change lands.
