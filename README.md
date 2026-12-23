# pdlc

A Claude Code plugin for one-developer builds. The owner runs a coordinator session that drives an advisor session and one fresh builder session per task through Rex. Every change lands through a reviewed PR that merges only on the owner's word. Project facts (paths, commands, hard rules, owner-only tasks, protected folders) live in a per-project profile, so the agents stay generic.

`SPEC.md` is the full design.

## What is in it

| Path | What it does |
|---|---|
| `lib/pdlc_profile.py` | Reads the profile registry and each profile's `workflow.toml`, finds the profile for a folder, and lists every protected entry. The only code that reads these files or writes the registry. |
| `hooks/protected_bash_guard.py` | PreToolUse hook for Bash and Monitor. Refuses a command that names a protected folder, or expands, assigns or prints its variable (`$VAR`, `VAR=`, `printenv VAR`), in any registered profile. Fails closed: any error blocks. |
| `hooks/print_rules.py` | SessionStart hook. Prints the session's `workflow-rules.md` into context on startup, resume, clear, compact and fork, so the rules survive `/clear` and compaction. Prints nothing outside a profile. |
| `hooks/clean_room_guard.py` | PreToolUse hook for a clean-room session, installed in its staging folder by `wf-stage`. Allows reads only inside the folder, writes only to the `--writable` files, and refuses every tool not on its allow list, Bash included. Web fetch and web search are allowed. Fails closed: any error blocks. |
| `hooks/hooks.json` | Registers `protected_bash_guard.py` and `print_rules.py` with `${CLAUDE_PLUGIN_ROOT}`. The clean-room guard is installed by `wf-stage` instead. |
| `bin/wf-init` | Sets up a project: creates the profile from `templates/` (never overwriting a file), puts the state files in the product repo, excludes them from git, and registers the profile. Also installs the user-level guard copy and prints its settings entry, and removes a registry entry. Run `bin/wf-init --help`. |
| `bin/wf-check` | Proves the guard blocks the way Claude Code runs it: pipes `ls <needle>` and `echo $<variable>` for each protected entry through every guard entry in `~/.claude/settings.json`, each kit's `settings.json` (found with `claude-kit kits`, or given with `--settings`) and the plugin's `hooks.json`. Also checks the registry exists, the installed guard copy matches the plugin, each rules file fits the rules hook, no profile still holds a template placeholder such as `owner = "<owner>"`, and every guard entry sets `"onFailure": "block"`. Exit 1 on any failure. Run `bin/wf-check --help`. |
| `bin/wf-stage` | Builds a clean-room folder from a manifest: copies the listed files and folders (refusing symlinks), extracts `##` sections, writes the output of profile scripts, runs an optional pre-flight script first, and installs the agent file and the clean-room guard with its `.claude/settings.json` hook. Refuses an existing `--out`. Run `bin/wf-stage --help` for the manifest format. |
| `bin/wf-session` | Drives a Claude Code session running in Rex, for the coordinator: `wait` until it is idle, `wait-for` the done file it creates when it stops, `tail` its last lines, `send` it a prompt, or ask if it is `busy`. `-b BLOCK` picks the session's terminal block. Run `bin/wf-session --help`. |
| `agents/coordinator.md`, `agents/advisor.md`, `agents/builder.md` | The generic agents, started with the commands in "Install and setup", step 6. The coordinator drives the sessions through Rex and alone merges, on the owner's word. The advisor reviews PRs (mutation-testing every code PR) and writes task prompts. The builder builds one task, test first, and deals with the session that sent its prompt. Each reads its project's facts from the profile, and each restart procedure runs `wf-check`. |
| `templates/` | The starting `workflow.toml`, `workflow-rules.md`, `decisions.md`, `handoff.md`, `carry-forward.md` and `rulings.md`. |

## Install and setup

You need Claude Code 2.1.295 or later (the guard entry's `"onFailure": "block"` needs it), `python3` 3.11 or later on PATH, `git`, and a product repo on GitHub. The agents open, review and merge its pull requests with GitHub's `gh` command, so install that and log in with `gh auth login`. You also need two tools:

- [Rex](https://www.superlogical.com/rex), the terminal multiplexer the sessions run in. The coordinator starts, reads and types into the other sessions with its `rex` command.
- [`claude-kit`](https://github.com/malston/claude-kit), a script that starts Claude Code with a named config folder, called a kit. The advisor and the builders start under one.

The steps use `<pdlc>` for your clone of this repo, `~/code/pdlc-workflow` if you follow step 1. From a terminal, run the `bin/` scripts by path. Inside a Claude Code session with the plugin enabled, they are on the Bash tool's PATH.

### 1. Install the plugin in every config a role starts under

Clone this repo. Claude Code loads the plugin from the clone, so keep it where it is:

```sh
git clone https://github.com/malston/pdlc-workflow.git ~/code/pdlc-workflow
```

The clone is also a plugin marketplace, named `pdlc-local`, that holds one plugin, named `pdlc`. Each kit has its own config folder, so install the plugin once per kit. `claude-kit kits` lists each kit and its folder. For a kit named `work` whose folder is `~/.claude-work`:

```sh
CLAUDE_CONFIG_DIR=~/.claude-work claude plugin marketplace add ~/code/pdlc-workflow
CLAUDE_CONFIG_DIR=~/.claude-work claude plugin install pdlc@pdlc-local --scope user
CLAUDE_CONFIG_DIR=~/.claude-work claude plugin details pdlc@pdlc-local
```

Do this for each kit the coordinator, the advisor or a builder starts under. For the default `~/.claude`, leave out the `CLAUDE_CONFIG_DIR=~/.claude-work` part, in a shell where that variable is not already set.

`claude plugin details` should list three agents (builder, coordinator, advisor) and two hooks (PreToolUse, SessionStart). A marketplace added from a local path loads its relative-path plugins in place (code.claude.com/docs/en/plugins/loading.md), and `claude plugin list`, run with the same `CLAUDE_CONFIG_DIR`, shows the plugin "Read from" this folder. So an edit here takes effect at the next session start or `/reload-plugins`, with no reinstall.

### 2. Install the user-level guard

Plugin hooks run only where the plugin is enabled, so the protected-folder guard is also installed at user level:

```sh
<pdlc>/bin/wf-init --install-guard
```

It copies the guard to `$PDLC_HOME/hooks/pdlc/` (`$PDLC_HOME` defaults to `~/.claude`) and prints a PreToolUse entry. Add that entry to the `"PreToolUse"` list under `"hooks"` in `~/.claude/settings.json` and in each kit's `settings.json`. The file needs this shape. If `"hooks"` or `"PreToolUse"` is missing, add it next to the keys already there:

```json
{
  "hooks": {
    "PreToolUse": [
      <the entry wf-init printed>
    ]
  }
}
```

Run it again after a plugin update that changes the guard; `wf-check` fails while the installed copy differs.

### 3. Set up each project

```sh
<pdlc>/bin/wf-init --profile <profile folder> --root <product repo> [--root <folder> ...]
```

The profile folder lives outside the product repo, so nothing in it can ship with the product. The first `--root` is the product repo; add any other folder a session for this project starts in. Then fill in the profile:

1. Fill in every `<...>` placeholder in `workflow.toml`.
2. Set the project's commands under `[commands]`. The agents run `test` and `lint` on every code task. Leave `""` for a command the project does not have.
3. Point `spec_files` at files the product repo has, in priority order: the first one wins. The agents expect a spec, a task list with each task's acceptance criteria, and a plan.
4. Write the project's hard rules in `workflow-rules.md`, at most 9,000 characters.
5. For each folder no session may open, uncomment the `[[protected]]` block in `workflow.toml` and fill it in, one block per folder. With no entries nothing is protected, and `wf-check` still passes ("no protected entries, so no canary calls").

`wf-check` finds a placeholder you missed, but not an empty command or a spec file that does not exist. "Profiles" below has the format; `bin/wf-init --help` has the details.

### 4. Add the Read deny rule by hand

A plugin cannot ship `permissions.deny`, and the Bash guard sees only command text. For each `[[protected]]` entry from step 3, add a deny rule for its folder to the settings files from step 2:

```json
{
  "permissions": {
    "deny": ["Read(~/<folder>/**)"]
  }
}
```

`~/` starts at your home folder, and two leading slashes, `//Users/...`, make an absolute path. Use one of those two forms: a single leading `/` is relative to the settings file's location, so in `~/.claude/settings.json` it means `~/.claude/...` (code.claude.com/docs/en/permissions.md). The rule also covers Edit and Write on that path, but not NotebookEdit, and a script can still open the folder, so the agents keep the rule themselves.

### 5. Check

```sh
<pdlc>/bin/wf-check
```

It checks `~/.claude/settings.json`, the `settings.json` of each kit a profile names (`kit` in `workflow.toml`, found with `claude-kit kits`) and the plugin's `hooks.json`. A kit no profile names, such as a separate coordinator kit, needs `--settings <file>`. `--settings` replaces the default files, so name every file to check: `~/.claude/settings.json` and each kit's. It names each guard entry it runs, with the results below it, and ends with `wf-check: all checks passed`. A line that says FAIL, NOT BLOCKED or ERROR is a problem, and it then exits 1. The coordinator and the advisor run it again at every restart, and a builder before it starts.

`wf-check` runs the guard itself, not through Claude Code. So when a profile has a `[[protected]]` entry, also do one live test under each config: start `claude --permission-mode bypassPermissions` in a shell where `CLAUDE_CONFIG_DIR` is not set (`claude-kit <kit> --permission-mode bypassPermissions` for a kit) and ask it to run `ls <needle>`. It passes only when the guard's own message appears, "Refused: this command names a protected folder". Claude declining by itself, or "No such file or directory", does not show that the guard ran.

### 6. Start each role

The coordinator drives the other sessions through Rex, so start each role in a Rex session, in a folder the profile covers. `<prefix>` is `session_prefix` and `<kit>` is `kit` in `workflow.toml`.

```sh
rex new <prefix>-coordinator -c <product repo> --keep-open --interactive -- claude --agent pdlc:coordinator --effort high -n <prefix>-coordinator
rex new <prefix>-advisor -c <product repo> --keep-open --interactive -- claude-kit <kit> --agent pdlc:advisor --effort high -n <prefix>-advisor
```

`--effort high` is on each command because Claude Code ignores an agent's own `effort` setting when the agent is the main session (seen with Claude Code 2.1.347). If the coordinator starts under a kit, use `claude-kit <kit>` in place of `claude` there too. The coordinator starts each builder itself, one per task, in a worktree of its own (`agents/coordinator.md`, "Driving sessions"). `--interactive` reads your shell's startup files, so `claude-kit` and `rex` are on PATH. If those files set `CLAUDE_CONFIG_DIR`, the coordinator's plain `claude` starts under that config.

Check which Python a session started this way finds:

```sh
rex new python-check -c <product repo> --keep-open --interactive -- python3 --version
```

It must print 3.11 or later, or the guard refuses every Bash call. An older version means a system folder comes before your version manager's in PATH. This happens with mise when the Rex server was started from a shell where mise was already active. Put the version manager's own launcher in front of the command, for example `-- mise exec -- claude-kit <kit> ...`. End the check with `rex kill python-check`.

### 7. Run the first task

The first time a role starts in a repo, Claude Code may ask whether you trust it. Answer that first. Then nothing happens until you type a message:

1. In each session, type `Run your restart procedure.` Each one runs `wf-check` and tells you where the build stands. The coordinator then waits for you.
2. Ask the advisor for the first task's prompt. It saves the prompt in the state folder, as `prompts/task-<id>.txt`.
3. Tell the coordinator to start that task. It starts a builder in a new worktree and sends it the prompt.
4. When the builder is ready to push, the coordinator asks you. After your yes, the builder opens a PR.
5. The advisor reviews the PR, and the coordinator sends any fix list back to the builder.
6. When the advisor reports ready and the checks pass, the coordinator asks you to merge. It merges only after you say so.

The coordinator keeps the current state in `handoff.md`. When its context is 70% full, it updates that file and tells you it needs a restart. End the session with `rex kill <prefix>-coordinator`, since quitting Claude leaves the Rex session and its label behind. Then start a new one with step 6's command, and type `Run your restart procedure.` again.

### Adding another project

The clone in step 1 and the guard copy in step 2 are made once per machine. The plugin install and the guard entry are done once per config, not once per project. When the plugin is already installed in every config the new project's roles start under, and the guard entry is already in each of their `settings.json` files, a new project needs steps 3 to 7:

1. Run `wf-init --profile` for the new repo and fill in its profile (step 3). Give it a `session_prefix` no other project uses, since its Rex session labels and builder worktree names are built from it.
2. Add a Read deny rule for each of its `[[protected]]` entries to every settings file from step 2 (step 4). Skip this when the project protects no folder.
3. Run `wf-check` (step 5).
4. Start the roles with step 6's commands, using the new profile's `session_prefix` and `kit`, and run the first task (step 7).

If a role for the new project starts under a config that is missing the plugin or the guard entry, set that config up first: install the plugin there (step 1), add the guard entry to its `settings.json` (step 2), and add the Read deny rule for every project's `[[protected]]` entries to it (step 4). `wf-check` does not check deny rules, so a missed one shows up nowhere.

### Removing or moving a project

Unregister a profile folder before you delete or move it:

```sh
<pdlc>/bin/wf-init --remove <profile folder>
```

If a registered profile folder is missing, the guard blocks every Bash call in every session that runs it, whatever the project. To fix that, restore the folder, or run the command above from a plain terminal.

`--remove` changes only the registry. The guard stops protecting that project's `[[protected]]` folders, and the profile folder, the state folder and the Read deny rules stay until you delete them. After a move, run `wf-init --profile` with the new folder and the same roots, and correct any path in `workflow.toml` that pointed into the old one, such as `decision_log` or a command.

If the product repo moves, its sessions stop finding the profile, and no error says so. Set `product_repo` in `workflow.toml` to the new path, then run `wf-init --profile` with the same profile folder and the new roots. Also fix any command in `workflow.toml` and any Read deny rule that holds the old path.

### Upgrades

Every config loads the plugin from this folder, so upgrading means updating this folder. Do it between tasks, with nothing in flight.

1. Pull the new version: `git -C <pdlc> pull`.
2. Run `<pdlc>/bin/wf-check`. If it says an installed guard copy differs from the plugin, run `<pdlc>/bin/wf-init --install-guard` and check again. The settings entries already point at the installed copy, so they stay as they are.
3. Compare each profile's `workflow.toml` with `templates/workflow.toml` for keys the new version added. `wf-check` fails, naming the key, on a key the new version no longer knows.
4. Restart the running sessions so they pick up the new agent text. The hook scripts and `bin/` scripts run from this folder on every call, so those change at once, even in a session that has not restarted. A change to `hooks/hooks.json` itself (a new hook or matcher) takes effect only at the next session start or `/reload-plugins`.

All of this rests on each config loading the plugin in place from this folder, as the docs say. A live check confirmed it on Claude Code 2.1.347: the agent text, `bin/` and the hooks all came from this folder, though the install record names a copy under `plugins/cache/`.

At its next restart, the coordinator writes the new plugin commit into `handoff.md`, and adds a decision log entry when the plugin commit changed mid-milestone and the agent files changed.

## Profiles

A profile is a folder outside the product repo holding `workflow.toml` and `workflow-rules.md`. A user-level registry maps folder roots to profiles. Its path is `~/.config/pdlc/profiles.toml`, or `PDLC_REGISTRY` when set to an absolute path or one starting with `~`:

```toml
[[profile]]
path = "~/code/<agents-repo>/agents/<project>"
roots = ["~/code/<product-repo>", "~/code/<agents-repo>"]
```

A folder belongs to the profile with the longest root that contains it. A git worktree with no matching root uses its main checkout, so builder worktrees find the product repo's profile. `SPEC.md` ("The per-project profile") lists every `workflow.toml` key.

A protected entry in `workflow.toml` looks like this:

```toml
[[protected]]
needle = "<folder-name>"
variable = "<FOLDER_VARIABLE>"
message = "What to do instead."
```

## Development

The code uses only the Python standard library, 3.11 or later (`tomllib`).

```sh
python3 -m unittest discover -v tests   # the suite; CI runs it on Python 3.11 and 3.14
claude plugin validate .                # plugin manifests and hooks.json; CI runs it too
```

Tests use temp folders and never touch `~/.config/pdlc` or `~/.claude`. `tests/test_forbidden_words.py` fails when a tracked file holds a forbidden name; the list is stored as keyed hashes in `tests/forbidden-words.hmac`. The key is not in the repo; the test reads it from `PDLC_FORBIDDEN_WORDS_KEY` and skips the repo scan when it is unset. In CI it fails instead, except for a pull request from a fork, which GitHub gives no secrets: there the scan is skipped with a warning, and the owner scans the pull request before merging it.

`AGENTS.md` has the working rules for coding agents in this repo, including how each change lands.

## License

MIT. See [LICENSE](LICENSE).
