# Reference

What each part of the plugin does, and how a project's settings are stored. [`SPEC.md`](../SPEC.md) is the full design.

## What is in it

| Path | What it does |
|---|---|
| `lib/pdlc_profile.py` | Reads the profile registry and each profile's `workflow.toml`, finds the profile for a folder, and lists every protected entry. The only code that reads these files or writes the registry. |
| `lib/pdlc_settings.py` | Finds the settings files that need the guard entry (`$PDLC_HOME/settings.json` and that of each kit a profile names) and judges the entry in each. `wf-check` and `wf-init --install-guard` share it, so an entry `wf-check` fails is never one `wf-init` calls good. |
| `lib/pdlc_inbox.py` | Reads `inbox.toml`, the [inbox's settings](#the-inbox), for `wf-inbox` and `wf-start --inbox`. |
| `lib/pdlc_rex.py` | Names the program in front in a Rex block, for `wf-session` and `wf-inbox`. Waits until a shell is at its prompt, for `wf-start` and `wf-session`. |
| `hooks/protected_bash_guard.py` | PreToolUse hook for Bash and Monitor. Refuses a command that names a protected folder, or expands, assigns or prints its variable (`$VAR`, `VAR=`, `printenv VAR`), in any registered profile. Fails closed: any error blocks. |
| `hooks/inbox_guard.py` | PreToolUse hook for Bash and Monitor. Lets the `pdlc:inbox` agent run only `wf-inbox`, `wf-inbox PROJECT` and `wf-inbox --help`, without a permission prompt, and refuses anything else from it, a run in the background or outside the sandbox included. Every other session's commands pass, also those of an inbox that was moved to the background, where Claude Code drops the agent. So `wf-start` starts the inbox with `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`, and it cannot be moved. Fails closed: any error blocks. |
| `hooks/print_rules.py` | SessionStart hook. Prints the session's `workflow-rules.md` into context on startup, resume, clear, compact and fork, so the rules survive `/clear` and compaction. Prints nothing outside a profile. Also adds a line to `session-start.log` in the plugin's data folder, with the session's agent, id, title, folder and transcript path, for `wf-start --resume`. |
| `hooks/clean_room_guard.py` | PreToolUse hook for a clean-room session, installed in its staging folder by `wf-stage`. Allows reads only inside the folder, writes only to the `--writable` files, and refuses every tool not on its allow list, Bash included. Web fetch and web search are allowed. Fails closed: any error blocks. |
| `hooks/hooks.json` | Registers `protected_bash_guard.py`, `inbox_guard.py` and `print_rules.py` with `${CLAUDE_PLUGIN_ROOT}`. The clean-room guard is installed by `wf-stage` instead. |
| `bin/wf-init` | Sets up a project: creates the profile from `templates/` (never overwriting a file), puts the state files in the product repo, excludes them from git, and registers the profile. Also installs the user-level guard copy, prints its settings entry when a settings file lacks a working one, and removes a registry entry. With no arguments, it points a new project to `wf-start --kit <kit>`. Run `bin/wf-init --help`. |
| `bin/wf-check` | Proves the guard blocks the way Claude Code runs it: pipes `ls <needle>` and `echo $<variable>` for each protected entry through every guard entry in `~/.claude/settings.json`, each kit's `settings.json` (found with `claude-kit kits`, or given with `--settings`) and the plugin's `hooks.json`. With nothing protected, it runs one harmless call through each guard entry instead, and fails on one that does not let it through, such as an entry whose Python is gone. Also checks the registry exists, the installed guard copy matches the plugin, each rules file fits the rules hook, no profile still holds a template placeholder such as `owner = "<owner>"`, every guard entry sets `"onFailure": "block"`, and in each file both Bash and Monitor reach a guard entry. Exit 1 on any failure. Run `bin/wf-check --help`. |
| `bin/wf-stage` | Builds a clean-room folder from a manifest: copies the listed files and folders (refusing symlinks), extracts `##` sections, writes the output of profile scripts, runs an optional pre-flight script first, and installs the agent file and the clean-room guard with its `.claude/settings.json` hook. Refuses an existing `--out`. Run `bin/wf-stage --help` for the manifest format. |
| `bin/wf-names` | Checks files for names that must not be published: `wf-names FILE...`. Prints the file and line of each hit, never the name. Exits 1 on a hit, and 2 if it could not check, such as with no key. To use it, set `names_check = "wf-names"` in a project's `workflow.toml`. The list it ships with, `lib/forbidden-words.hmac`, works only with this repo owner's key. Run `bin/wf-names --help` for the details. |
| `bin/wf-start` | Starts a project's coordinator in Rex: `wf-start PROJECT`. Takes the kit, folder and session name from the project's profile, and sends the first message. It starts every role with `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1` in front, so that its session cannot be moved to the background, where a role loses its limits ([why](../SPEC.md)). For a project that is not set up yet, run `wf-start --kit <kit>` in its folder; without `--kit` it lists your kits. Opens a new session, or a tab (`--window`), a pane (`--split`) or the current terminal (`--here`); those three work only inside Rex. If the coordinator's session is already open, goes to it instead. Switches only the Rex app on this machine, never one on a phone or another Mac; if it finds no such app, or more than one, it prints where to go. `wf-start --inbox` starts only the inbox, in the folder that holds `inbox.toml`, under the kit named there. `wf-start PROJECT --expert "SUBJECT"` starts only the project's expert on that subject, in the product repo; `--prompt` asks it one question in place of the list of decisions. With either one, a coordinator that is open stays open and keeps its job. It refuses a project that is not set up. With `--resume`, it restarts the coordinator, or with `--expert` and no subject the expert, with its last conversation and the current agent text. It finds that conversation in `session-start.log`, under the project's kit, and says which one it takes. It starts nothing when it finds none, when the conversation is still open, or when it cannot tell. If it finds none there but one under another kit, it gives the command to go on under that kit, and the `claude-kit move` command that copies the conversation to this one. A resumed coordinator gets the usual first message, and a resumed expert none; `--prompt` replaces either. The [user guide](user-guide.md#restart-the-coordinator) says when to resume and when to start fresh. Run `bin/wf-start --help`. |
| `bin/wf-inbox` | Prints one report of what waits for the owner: open issues in the beads task list labelled `human`, `ready-for-human` or `needs-info`, the Rex sessions where Claude is running, with the last lines of those that are idle or at a prompt, and each handoff's "Waiting on the owner" section. `wf-inbox PROJECT` reports on one project, with all its issues that are not closed. Changes nothing. Reads only the screens that a profile or `open_screens` covers, and says what it could not read. Run `bin/wf-inbox --help`. |
| `bin/wf-session` | Drives a Claude Code session running in Rex, for the coordinator: `wait` until it is idle, `wait-for` the done file it creates when it stops, `tail` its last lines, `send` it a prompt, ask if it is `busy`, or print its `state` (busy, idle or an open prompt) with its last lines. It takes a session's label or its ID. `send` refuses while a prompt is open in that session, since Enter would choose the highlighted answer, and refuses text that quotes a prompt's closing words. It uses the terminal block where Claude is running, whichever is focused. When a session's only block has a shell in front, `send` types only a command that starts Claude, once that shell is at its prompt, with or without `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1` in front, and with no other variable. `-b BLOCK` picks a block by hand, whatever runs there, and `send` then types any command; an open prompt still stops it. Run `bin/wf-session --help`. |
| `agents/coordinator.md`, `agents/advisor.md`, `agents/builder.md` | The generic agents, started with the commands in [Setup, step 6](setup.md#6-start-each-role), each with `CLAUDE_CODE_DISABLE_AGENT_VIEW=1` so that a role stays in front. The coordinator offers to set up a project that has no profile, starts the advisor and the builders, drives the sessions through Rex, and alone merges, on the owner's word. It starts each builder with `--add-dir` and the main checkout's `<state_dir>/reports`, so that a builder's report does not stop at a permission prompt ([why](../SPEC.md)). A [rule in the settings](setup.md#have-claude-code-ask-before-a-merge) has Claude Code ask the owner before the merge command runs. The advisor reviews PRs (mutation-testing every code PR) and writes task prompts. The builder builds one task, test first, and deals with the session that sent its prompt. When a change affects what the app does, or the verify skill itself, the builder and the advisor each run the app with the project's [verify skill](setup.md#3-set-up-each-project). Each role reads its project's facts from the profile, and each restart procedure runs `wf-check`. |
| `agents/inbox.md` | The inbox, started with `wf-start --inbox`. Runs `wf-inbox` and answers "what needs me?" with one short list, most urgent first. It cannot send, answer or approve anything. [Set it up](setup.md#optional-the-inbox) once. |
| `agents/expert.md` | The expert on a subject the owner does not know well. The owner starts it with `wf-start PROJECT --expert "SUBJECT"`, and the advisor can start it with one question. Researches on the web, and gives the usual practice with its sources and one of three labels: established practice, judgment or not verified. Writes a draft of a principles file, where nothing counts until the owner decides it. Has no shell. See [when not to use it](setup.md#optional-the-expert). |
| `templates/` | The starting `workflow.toml`, `workflow-rules.md`, `decisions.md`, `handoff.md`, `carry-forward.md` and `rulings.md`. Also `security-principles.md`, which you copy into a product repo by hand if security matters there ([setup](setup.md#3-set-up-each-project)), and `upkeep.md`, the prompt for an optional weekly report ([setup](setup.md#optional-a-weekly-upkeep-report)). |
| `.claude/skills/verify/` | For work on this repo only, and not part of what the plugin gives a project. A skill that runs every script in `bin/` and every hook in `hooks/` of its checkout with the real Rex, beads and `claude-kit`, in a temp folder, and checks what they print. [Development](development.md#run-the-scripts-for-real) says how to run it. |

## Profiles

A profile is a folder outside the product repo holding `workflow.toml` and `workflow-rules.md`. A user-level registry maps folder roots to profiles. Its path is `~/.config/pdlc/profiles.toml`, or `PDLC_REGISTRY` when set to an absolute path or one starting with `~`:

```toml
[[profile]]
path = "~/code/<agents-repo>/agents/<project>"
roots = ["~/code/<product-repo>", "~/code/<agents-repo>"]
```

A folder belongs to the profile with the longest root that contains it. A git worktree with no matching root uses its main checkout, so builder worktrees find the product repo's profile. [`SPEC.md`](../SPEC.md) ("The per-project profile") lists every `workflow.toml` key.

A protected entry in `workflow.toml` looks like this:

```toml
[[protected]]
needle = "<folder-name>"
variable = "<FOLDER_VARIABLE>"
message = "What to do instead."
```

An entry needs a `needle`, a `variable` or both. `needle` is the folder's name. A path, which is anything with a `/` in it or a `~` at the start, is an error: the guard sees only a command's text, and there a path can be written in many ways. The name matches anywhere in a command, so choose a distinctive one: `private` also blocks `ls /private/tmp/x`.

## The inbox

The inbox reads its settings from `inbox.toml`, in the same folder as the registry:

```toml
kit = "<kit>"                               # the claude-kit kit it starts under
tasks = "<folder of your beads task list>"
open_screens = ["~/code/<folder>"]          # folders with no profile whose screens it may read
closed = ["<session label>", "~/<folder>"]  # sessions it never reads, whatever covers them
may_compare = []                            # see below
```

`kit` and `tasks` are required. The other three are empty when left out. An unknown key is an error. Folders are full paths or start with `~`, and each covers what is inside it. One that holds a whole repo also covers that repo's git worktrees. A folder that is only a part of a repo does not cover its copy in a worktree, so list that copy too, or the whole repo.

`may_compare` holds names of variables from `[[protected]]` entries, never their values. `wf-inbox` may then look up such a folder, only to stay out of it, and never shows where it is. While a protected variable is not listed, not set, or does not lead to a folder, `wf-inbox` reads no screen at all and says why. Whether to list one is the owner's decision, one variable at a time. [`SPEC.md`](../SPEC.md) ("The inbox") has the limits.
