---
name: verify
description: Runs every script in bin/ and every hook in hooks/ of this checkout for real, with the real Rex, beads and claude-kit, in a temp folder, and checks what they print. Use it before a commit that changes bin/, hooks/, lib/ or templates/, when you review such a change, and to try a changed script or hook by hand and look at its real output.
---

# Verify pdlc

The test suite uses a fake `rex`, `beads` and `claude-kit`. This runs the scripts and hooks with the real ones. It costs nothing, starts no Claude session and takes about 15 seconds. It runs `claude` only to ask which sessions are running (`claude agents --json`), in the temp home folder.

## 1. Run it

From the top of the checkout that holds the change, a worktree included:

```sh
python3 .claude/skills/verify/verify.py
```

It sets up, runs and cleans up. It runs the scripts of the checkout it sits in, not the `wf-` commands on your PATH, which are the installed plugin's. Check that its first two lines name your checkout and commit.

It runs that checkout's code with your own rights, so never run it on a pull request from a fork.

| Last line | Exit code | What to do |
|---|---|---|
| `PASSED` | 0 | Go on to step 2 |
| `FAILED` | 1 | A result was wrong. It shows the command, what was expected and what came. Find the cause. Change a check in `verify.py` only when the new result is what the task asks for |
| `INCOMPLETE` | 2 | A part could not run, such as with no Rex. It says which and why. This is no pass: report what did not run |
| `INTERRUPTED` | 130 | Run it again |

`--verbose` shows every command and its full output.

It needs Python 3.11 or later as `python3`, and `git`, `rex`, `beads`, `claude-kit` and `claude` on PATH. A new worktree needs nothing else.

## 2. Try your own change

A pass shows that what worked before still works. It does not show that a new behavior works. So keep the folder and run what you changed there:

```sh
python3 .claude/skills/verify/verify.py --keep
```

At the end it prints a folder with two commands, `run` and `clean`:

- `<folder>/run wf-inbox acme` runs this checkout's `wf-inbox` in the made-up project `acme`, with the temp home folder and the private Rex server. Anything you run without `<folder>/run` in front uses your real files and the real Rex.
- `<folder>/run rex session ls` lists the open sessions. The private server takes no more than the three that are open. To open another, first end one with `<folder>/run rex kill LABEL`, then give the new one its own program: `<folder>/run rex new LABEL --shell=none -- /bin/cat`.
- For a hook, give it its input: `echo '{"tool_name": "Bash", "tool_input": {"command": "ls acme-sealed"}}' | <folder>/run python3 "$PWD/hooks/protected_bash_guard.py"`.
- `<folder>/clean` stops the private Rex server and removes the folder. Always run it when you are done.

Never run `wf-start` there without `--dry-run`, and never open a Rex session there without `--shell=none`. On macOS a shell that Rex starts goes through `login`, which brings the real home folder and PATH back, so `wf-start` would start the real Claude. The full server refuses such a session, but not once you have ended one.

Look at the real output, and put in your report which commands you ran and what you saw. If the change adds a behavior, add a check for it to `verify.py` too.

## What it runs

Each part gets a good case, and a refusal or failure where it has one.

| Part | What is checked |
|---|---|
| `wf-init` | Installs the guard copy, sets up a project, keeps its files on a second run, refuses a missing root, removes a project. Writes the home folder in the guard entry as `~/`, says so when a working entry spells it out, and prints full paths for a file that sets another `HOME` |
| `wf-check` | Fails on placeholders, on a missing guard entry, on one that covers Bash and not Monitor, on a guard that lets a call through and on a needle written as a path. With nothing protected, fails on a guard entry whose Python is gone. Passes when all is filled in, and passes the same guard entry under a second home folder, with a space in its name |
| `hooks.json` | Runs the right hooks for each tool and each kind of session start, and blocks when a guard cannot start |
| `print_rules.py` | Prints the rules in a project, nothing outside one, and one line for a broken registry. Logs the session's id, title and transcript path |
| `protected_bash_guard.py` | Refuses a made-up protected folder and its variable, allows a plain command, blocks on a broken registry and on a needle written as a path, without repeating the path |
| `inbox_guard.py` | Holds the inbox agent to `wf-inbox`, and leaves other agents alone |
| `wf-stage` | Builds a folder with exactly the files in the manifest, and refuses to do it twice |
| `clean_room_guard.py` | As `wf-stage` installs it: allows a read inside and the writable file, refuses the rest |
| `wf-names` | A clean file, a file with a name, no key, and the wrong key. The first two use a copy with a made-up list |
| `wf-start` | `--dry-run` only: a coordinator, an expert, the inbox, an unknown project and kit, a session that is open. `--resume` that finds a conversation in a log the hook wrote, finds none, works from a shell that has `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`, cannot tell whether it is open, and names one under another kit. The commands it shows turn agent view off |
| `wf-pull` | Refusals only: a machine that ssh cannot reach, and a name that ssh would read as an option |
| `wf-session` | Sends a message, reads the screen, waits for a done file, refuses to type a message into a shell. Types the command that starts a role there, and refuses it with another variable |
| `wf-inbox` | Reports an issue from a real task list and a waiting item from a handoff, and says what it could not read |

## Not covered

No Claude session starts here, and nothing plays Claude, Rex, beads or `claude-kit`, so these have not been run. Say so in your report when your change touches one:

- A session with Claude in front: a busy screen, an open prompt, `wf-session` choosing among several tabs, and `wf-inbox` listing a session and reading its screen.
- A conversation that is really resumed, and `wf-start --resume` refusing one that is open.
- A real start by `wf-start`, with `--window`, `--split` and `--here` too, and the switch to the session in the Rex app.
- Whether Claude Code itself runs the hooks and loads the agents. The hooks run here by the commands in `hooks.json`, but Claude Code does not start them.
- A project that `wf-pull` really moves, since that needs a second machine, and with `--start` the sessions it closes there. To try it, run it with `HOME`, `PDLC_HOME` and `PDLC_REGISTRY` set to a temp folder that has a copy of `~/.claude/kits`.
- The agent files in `agents/`, and `wf-names` with the real list of names.
