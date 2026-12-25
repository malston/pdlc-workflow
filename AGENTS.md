# AGENTS.md

Working rules for any coding agent in this repo. What the plugin is for is in `README.md`, what each part does in `docs/reference.md`, and the design in `SPEC.md`.

## How work lands

- One task per branch, named for what it does, cut from `main`. Test first: a red test, then the code.
- Before every push, run the suite with the forbidden-words key set, and `check-names`, Mark's private names check kept outside this repo, on the changed files, the commit messages and the PR body.
- Ask Mark before each push. Open the PR after his yes. Its body lists the task's acceptance lines and how each is met.
- The pdlc advisor reviews each PR against `SPEC.md` and the acceptance lines, runs the suite, mutation-tests changed guard, hook and script lines, and reports ready or a fix list.
- A PR that changes `hooks/`, `lib/` or guard code also gets a fresh-context reviewer, which sees only the diff, the task's acceptance lines and the outcome in the task's prompt. The advisor starts it and reports its findings next to its own.
- Merge only on Mark's word, with `gh pr merge --merge --match-head-commit <full sha>`, CI green and the advisor's verdict ready.
- A PR from a fork gets no secrets, so CI skips its forbidden-words scan.
  - Never run a fork's code, or start a Claude session in a checkout of it, on a machine that holds the key file. With or without the variable set, its code could read the file. The advisor and the fresh-context reviewer do not run it either, and rely on CI.
  - Before merging, pull `main`, and from that checkout, with the key set, run `git fetch origin pull/<n>/head`, then `python3 tests/forbidden_words.py --scan FETCH_HEAD`. It prints the commit it read. The advisor's verdict must be for that commit, and that commit goes to `--match-head-commit`, since the fork can push again after the scan.
  - Read every changed line, with `git diff main...<the commit it printed>`. Once the PR is on `main`, the suite runs code from the whole repo with the key, in CI and on Mark's machine.
- Never pass `--delete-branch`. Delete a merged local branch with `git branch -d`. Deleting a remote branch or an unmerged branch needs Mark's OK.
- A task that adds or changes a component updates `SPEC.md` and the table in `docs/reference.md` in the same PR. `README.md` and `docs/user-guide.md` are for readers who do not code: keep them short and in plain words, and put technical detail in the other files under `docs/`.

## Commands

```sh
python3 -m unittest discover -v tests   # the suite; must pass with no stray output
claude plugin validate .                # plugin manifests and hooks.json
```

CI runs the suite on Python 3.11 and 3.14, and `claude plugin validate .`. Run both locally before a push, the suite on both Pythons. The code uses only the standard library, and 3.11 is the floor (`tomllib`).

## Code rules

- `lib/pdlc_profile.py` is the only code that reads or writes the registry (`profiles.toml`) and reads a profile's `workflow.toml`. Hooks and `bin/` scripts import it by the rule in `pdlc_profile.IMPORT_RULE` (put `<own folder>/../lib` on `sys.path`, then `import pdlc_profile`), which works from the plugin and from the installed copy. A guard or hook puts those lines inside its `try`. The module is not called `profile` because the standard library has a module by that name.
- Bad registry or profile data raises `ProfileError` with a message that says how to fix it. Callers print that message; they do not add their own wording for the same failure.
- Guards fail closed. Claude Code blocks a tool call only on exit 2, so a guard must turn every failure into exit 2: the version check runs first, every import is inside a `try`, and `run()` wraps `main()` so nothing escapes. A guard's top-level syntax must parse on Python 3.7, so an old interpreter reaches the version check.
- Hooks that only inform, such as `print_rules.py`, never block and never print a traceback. Any failure prints one line naming the problem and exits 0.
- Every hook and script takes its home folder and registry path from arguments or environment, with a default. Tests use temp folders and set `PDLC_REGISTRY` and `HOME`. They never read or write `~/.config/pdlc` or `~/.claude`.
- Tests that exercise a guard or hook run it as a subprocess, the way Claude Code does. Do not test mocked behavior.
- For guard and hook changes, mutation-test the changed lines: apply each small change in a temp copy of the repo and check that the suite fails.

## Text rules

- Never write a client or codename name in any file, commit message or PR body. The forbidden-words test fails on a tracked file that holds one; `check-names` is the main gate. The list holds keyed hashes (HMAC-SHA256); the key lives outside the repo in `~/.config/pdlc/forbidden-words.key`, and the test reads it from `PDLC_FORBIDDEN_WORDS_KEY`. Export it before running the suite (`export PDLC_FORBIDDEN_WORDS_KEY="$(cat ~/.config/pdlc/forbidden-words.key)"`): without it the repo scan skips locally and fails in CI. Never print the key. Add a word with `python3 tests/forbidden_words.py "word"` (key set) and append the hashes to `lib/forbidden-words.hmac`.
- Keep files ASCII. In tests, write other characters as `\u` escapes.
- No em dashes anywhere. Rewrite the sentence.
- Never print or commit credentials, API keys or `.env` contents.
