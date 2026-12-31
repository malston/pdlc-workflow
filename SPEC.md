# Spec: a reusable coordinator / advisor / builder workflow plugin

## Objective

A Claude Code plugin for one-developer builds that can be enabled on any project. One developer (the owner) runs a coordinator session that drives an advisor session and one fresh builder session per task through Rex. Every change lands through a reviewed PR that merges only on the owner's word. Project facts (paths, commands, hard rules, owner-only tasks, protected folders) live in a per-project profile, not in the agents.

## Plugin layout

Plugin name: `pdlc` (agents load as `pdlc:coordinator` and so on; rename before first install if you want another name).

```text
.claude-plugin/plugin.json       name, description, version
.claude-plugin/marketplace.json  local marketplace with this one plugin
agents/coordinator.md            drives the sessions through Rex; the only role that merges
agents/advisor.md                writes task prompts and reviews PRs
agents/builder.md                builds one task, test first
agents/inbox.md                  lists what every project needs from the owner; read-only
agents/expert.md                 researches a subject the owner does not know well; advises only
bin/wf-start                     starts a project's coordinator, its expert, or the inbox, in Rex, for the owner
bin/wf-session                   Rex driver (wait, wait-for, tail, send, busy, state), each with -b BLOCK
bin/wf-inbox                     reports issues, sessions and handoffs that wait for the owner; read-only
bin/wf-init                      sets up a project: profile, registry entry, memory files, excludes
bin/wf-check                     runs a canary Bash call through the guard per protected entry, or a harmless one when nothing is protected
bin/wf-stage                     builds a clean-room folder from a manifest
bin/wf-pull                      moves a project from another machine to this one, over ssh
bin/wf-names                     checks files for names that must not be published
hooks/hooks.json                 PreToolUse Bash|Monitor -> protected_bash_guard.py, inbox_guard.py; SessionStart -> print_rules.py
hooks/protected_bash_guard.py    refuses commands that name a protected folder; entries read from registered profiles
hooks/inbox_guard.py             lets the inbox agent run wf-inbox and nothing else
hooks/print_rules.py             prints the session's workflow-rules.md, or nothing outside a profile
hooks/clean_room_guard.py        limits a clean-room session to its folder; writable files from arguments
lib/pdlc_profile.py              finds a session's profile through the registry (shared by hooks and bin/)
lib/pdlc_settings.py             finds the settings files that need the guard entry and judges it (shared by wf-check and wf-init)
lib/pdlc_inbox.py                reads inbox.toml (shared by wf-inbox and wf-start)
lib/pdlc_conversation.py         reads a role's conversations from session-start.log (shared by wf-start and wf-pull)
lib/pdlc_rex.py                  names the program in front in a Rex block (shared by wf-session and wf-inbox)
lib/pdlc_names.py                finds forbidden words by keyed hash (shared by wf-names and the tests)
lib/forbidden-words.hmac         the keyed hashes of the forbidden words
templates/                       workflow.toml, workflow-rules.md, handoff.md, decisions.md, carry-forward.md, rulings.md,
                                 security-principles.md, which the user copies into a product repo by hand,
                                 and upkeep.md, the prompt for a weekly scheduled session
tests/                           the suite; standard library only
.claude/skills/verify/           a skill for work on this repo, not part of the plugin: runs every script and hook for real
README.md                        what the plugin is for, in plain words
docs/user-guide.md               day-to-day use, in plain words
docs/setup.md                    install and per-project setup
docs/reference.md                what each part does; profiles
docs/development.md              running the tests
AGENTS.md                        working rules for coding agents in this repo
```

Facts from the Claude Code docs this layout rests on (checked 2026-12-07):

- Plugin agents are namespaced (`pdlc:advisor`) and can start a main session with `claude --agent pdlc:advisor`. Source: code.claude.com/docs/en/sub-agents.md.
- Plugin agents ignore `hooks`, `mcpServers`, `permissionMode`, and `initialPrompt` frontmatter. `model`, `effort` and `tools` are documented for subagents. Same source. For a session started with `--agent`, the docs say only that the main thread takes on the agent's "tool restrictions and model". A live check (Claude Code 2.1.347) showed such a session runs at the default effort level, so every start command passes `--effort high`. `model: opus` could not be told apart from the default model there.
- `bin/` is on the Bash tool's PATH while the plugin is enabled. Source: plugins/components.md.
- `${CLAUDE_PLUGIN_ROOT}` is substituted in agent Markdown but is not set in Bash. Source: plugins/manifest-reference.md.
- Plugin hooks merge with user and project hooks whenever the plugin is loaded. There is no documented way to scope one to an agent. Source: hooks.md.
- A plugin cannot ship `permissions.deny`. `docs/setup.md` tells the user to add the Read deny rule to their user or kit settings.
- An `ask` rule prompts in auto mode, and wins over an `allow` rule for the same command. `docs/setup.md` tells the user to add one for `gh pr merge` to their user and kit settings. It matches the command as written, so it is no security boundary: `gh api`, or an option before `pr`, gets past it. It is matched after a PreToolUse hook's `updatedInput`. Source: permissions.md, permission-modes.md, hooks.md. A live check on 2026-12-23 (Claude Code 2.1.358) confirmed it: with RTK's hook, which turns the command into `rtk gh pr merge`, only a rule for that form prompts.
- A marketplace added from a local path loads the plugin in place, so edits take effect at the next session start or `/reload-plugins`. Source: plugins/loading.md.

## The per-project profile

A profile is a folder holding `workflow.toml` and `workflow-rules.md`. It lives outside the product repo, for example in a private repo for agent files, so nothing in it can ship with the product.

**How a session finds its profile.** A user-level registry, `~/.config/pdlc/profiles.toml`, maps folder roots to profile folders:

```toml
[[profile]]
path = "~/code/<agents-repo>/agents/<project>"   # the profile folder
roots = ["~/code/<product-repo>", "~/code/<agents-repo>"]
```

Hooks use the `cwd` field of the hook's input JSON, which is the worktree root inside a worktree; `CLAUDE_PROJECT_DIR` can still point at the main checkout (code.claude.com/docs/en/worktrees.md), so hooks do not use it. `lib/pdlc_profile.py` resolves that folder in this order: the longest registered root that contains the folder; otherwise, inside a git worktree, the main checkout found with `git rev-parse --git-common-dir`, matched the same way. So builder worktrees (`<session_prefix>-build-<id>`) find the product repo's profile with no links, and a session started in any other registered root, such as the repo holding the profile, finds it too. No match means no profile. `wf-init` writes the registry entry. Tested on a temp repo with a temp worktree.

`workflow.toml` holds facts the agents and scripts need:

```toml
owner = "Mark"
product_repo = "~/code/<product-repo>"
spec_files = ["SPEC.md", "tasks/todo.md", "tasks/plan.md"]
state_dir = ".claude/advisor"          # handoff.md, carry-forward.md, rulings.md, prompts/, reports/
decision_log = "~/code/<agents-repo>/agents/<project>/decisions.md"
kit = "work"                           # wf-start, the advisor and the builders use claude-kit <kit>
session_prefix = "acme"                # Rex labels: acme-advisor, acme-build-task-<id>

[commands]
test = "uv run pytest"
lint = "uv run ruff check . && uv run ruff format --check ."
validate = "uv run acme validate"
live_test = "uv run --env-file ~/code/<product-repo>/.env pytest -m live"   # full path, so it works from builder worktrees
names_check = "wf-names"                   # run on changed files, commit message, PR body; "" = none

[owner_only]     # coordinator never decides or signs off; does mechanical steps when the owner asks
task_tags = ["[Approver]"]

[no_session]     # done from a plain terminal, never from any Claude session
task_tags = ["[Key holder]"]

[[protected]]    # read by the Bash guard; see Guards
needle = "acme-sealed"
variable = "ACME_SEALED_DIR"
message = "Run `uv run acme validate` to check the folder without opening it."
```

Any step that names a protected folder counts as `no_session`, tagged or not.

`workflow-rules.md` holds the project's hard rules in prose, written once for all the agents.

**Keeping the rules in context.** Agent files are the system prompt, so the generic rules in them survive `/clear` and compaction. A file an agent reads does not. So a plugin `SessionStart` hook (`print_rules.py`, on startup, resume, clear, compact and fork) prints the session's `workflow-rules.md` as plain stdout, which Claude Code adds to context. With no profile it prints nothing. Tests cover each trigger and a folder outside every profile.

- Size: hook stdout is capped at 10,000 characters; past that Claude gets only a 2,000-character preview. When the rules are over 9,000 characters, `print_rules.py` prints one line instead, naming the file, its size, and "read it in full before anything else", and `wf-check` fails on the size, so the rules never arrive cut short.
- Not documented: whether a plugin's SessionStart hook fires for a session started with `claude --agent pdlc:coordinator`. A live check on 2026-12-18 confirmed that it does (the hook also logs each start to `session-start.log` in the plugin data folder, with `source` and `agent_type`). If it does not fire, the fallback is that each agent's restart procedure reads `workflow-rules.md`. Whether the plugin's PreToolUse guard runs in such a session has not been checked; the user-level guard does not depend on it.

Sources for these facts: code.claude.com/docs/en/hooks.md (SessionStart, output limits).

**First start in a project.** When no profile covers the folder, or its files still hold template placeholders, the coordinator offers to set the project up. After the owner's yes it follows steps 3 to 5 of `docs/setup.md`. It asks about folders no session may open before it reads the repo, since nothing protects them yet, and leaves anything that names one to the owner. If the repo has no verify skill that runs the app, it offers to make writing one the first task. When setup is done it offers [the expert](#the-expert), once, and starts nothing. It writes the profile files before it registers them where it can, because `wf-check` reads every registered profile and fails on a placeholder. It starts the advisor and each builder the way `wf-start` starts the coordinator, by typing the command and first message into a shell, so a startup question cannot swallow the message. It starts the advisor itself, once the owner has given it work and no advisor session is running, and gets the task's prompt from the advisor before it starts a builder.

The generic agents keep everything that is not project-specific: restart procedure, 70% context rule, handoff and decision log rules, one-question-at-a-time with recommendation first, merge rules (only the coordinator merges; owner's word, advisor ready, CI green, `--match-head-commit`, no `--delete-branch`, and never a merge command reworded to avoid Claude Code's own prompt), force-push and rebase rules, worktree per builder, test-first, the review procedure (the advisor mutation-tests every code PR), running the app through the project's own verify skill when a change affects the app or the skill (`.claude/skills/verify/` in the product repo; the builder before it reports, the advisor again in its review, and the coordinator brings the owner the result before a merge), the prompt-writing procedure (each prompt names the outcome and the check that shows it, and the principles file and section when the task touches one; any number in it was set by the owner, the spec or the task list, and the advisor asks the owner when a needed one is missing), and the names check before every commit when `names_check` is set. The builder deals with the session that sent its prompt (normally the coordinator, which gets the owner's yes before any push), the protected-folder rule ends only when the owner removes the folder's `[[protected]]` entry, and the style rules address the owner by `owner`. What the owner agrees with the advisor or the expert directly reaches the coordinator through the owner: the advisor gives the owner a message for it, and the coordinator passes it on to the session whose work it changes, and has the advisor land the expert's draft.

**Weekly upkeep report.** `templates/upkeep.md` is the prompt for a local scheduled task in the Claude desktop app, which the user sets up by hand. It finds the profile from the line the SessionStart hook prints, so one prompt serves every project. It proposes at most five tasks with evidence, writes them to `<state_dir>/reports/upkeep-<date>.md`, and changes nothing else. It is told to stay out of `[[protected]]` folders, because the guard cannot stop a search of the whole repo that never names one. The coordinator mentions a new report at restart, and only the owner's picks become tasks. A proposal the owner neither picks nor turns down is listed as still open in each later report, so a security update cannot drop out of sight; one the owner turns down is marked declined in the report it came from, and is not listed again. It has to be a local task: a cloud one runs without user-level settings and plugins, so it would have no guard and no profile. Sources: desktop-scheduled-tasks.md, desktop.md, cloud-environments.md.

**Templates carry the logging rule.** `handoff.md` holds current state only and is rewritten, never appended; older state moves to a dated `handoff-archive-YYYY-MM-DD.md`. `decisions.md` holds real decisions and the owner's rulings that span tasks (time, context, decision, why), never merges, branch deletions or cleanup. A ruling about one change goes in that commit's body.

**Plugin version in use.** The plugin loads in place, so editing it changes agent text at the next session start, and two sessions can run different text. The coordinator's restart procedure writes the plugin repo's commit (`git -C ${CLAUDE_PLUGIN_ROOT} rev-parse --short HEAD`, the path substituted in the agent text) into the handoff. A change to an agent file mid-milestone gets a decision log entry.

**Starting the coordinator.** The owner runs `wf-start` from a terminal. It finds the project by name or folder, reads `kit` and `session_prefix` from its profile, and types the `claude-kit` command, first message included, into a shell that Rex opens. A project that is not set up has no kit to read, so for one with no `--kit`, `wf-start` gives the command to run, `wf-start --kit <kit>` in the project's folder, and lists the kits. For a name it does not know, it lists the projects that are set up and gives the same command. So does `wf-init` with no arguments. It types the command because a shell Rex opens itself has the owner's usual PATH, while a command handed to `rex new` can find an older `python3`, which the guard refuses. The shell also outlives `/exit`, so `wf-start <project> --here` can start the coordinator again in place. `--here` names the Rex session after the project, unless it already has a role's name, which the agents find each other by. A session labelled `<session_prefix>-coordinator` that is already open is shown, not started twice. So is one labelled `<folder name>-coordinator`: a project's first session gets that name before setup chooses a prefix. That name is left out when another project's folder or prefix has it, since the session could be either one's. It does not see one started with `--window` or `--split`, or with `--here` in another role's session, since that session keeps its own label. To show a session, it switches the Rex app connected on this machine and leaves a phone or another Mac as it is. With no app on this machine, or more than one, it prints where to go.

**Keeping a role in front.** One press of the left arrow on an empty prompt, or `/bg`, moves a Claude Code session to the background. Claude Code then goes on in a new session, and `--agent` is not among the flags it passes on (agent-view.md, "What carries over when you background"). Real sessions of Claude Code 2.1.358 showed on 2026-12-30 what that does to a role:

- It loses its limits. The inbox went from its one shell tool to every tool, and `inbox_guard.py` let any command run, since the hook no longer gets the agent's name.
- It loses its instructions after a `/clear` or a compaction there, and Claude Code compacts a full conversation by itself.
- The other roles lose it. Its Rex tab then shows Claude Code's list of sessions, and text typed there starts a new session.

So every command that starts a role has `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1` in front, which turns background agents and agent view off for that one session (env-vars.md): the commands `wf-start` runs and prints, those of the coordinator for the advisor and the builders, and those in `docs/setup.md`. With it, the left arrow did nothing and `/bg` and `/background` were unknown commands, after a `/clear` too, and a coordinator that had been moved and cleared got its role back when it was resumed. Helpers and shell commands in the background still worked. `env` is there because `NAME=1 command` does not work in every shell, and with `--here` there is no shell. No settings file changes, so the owner's other sessions can still move. The owner ruled this on 2026-12-30, over two ways that let a role move:

- `--settings '{"agent": "..."}'` keeps the role there, but `claude-kit` leaves out its own `--settings` when it sees one, which turns off shared memory. With two, Claude Code takes only the last.
- A hook could go only by the session's name, which is a guess. It would block a plain session that someone called `inbox`, and miss a role that was renamed. That the hook gets no agent proves nothing: SessionStart also gets none for a role that was never moved and was resumed in front.

Not covered:

- A role started by hand without the variable, or before this change. It is held once it is started again.
- `/fork` typed in the inbox. With agent view off, it starts a forked subagent (sub-agents.md), and the hook then gets the agent `fork`, so the inbox guard lets its commands run. `/subtask` does the same in a session that has agent view. Someone has to type either: the inbox has no tool that starts a helper.
- From which Claude Code version on the variable works. pdlc supports 2.1.295 and later, and only 2.1.358 was tried.

**Letting a builder write its reports.** A builder works in a worktree, where `<state_dir>` is a link to the state folder in the main checkout. In auto mode, Claude Code asks the owner about a write whose path is inside the working directory but leads out of it through a link, and does not leave it to its auto-mode check (permissions.md, "Writes through a symlink"; permission-modes.md, "How the classifier evaluates actions"). So a report or done file written to `<state_dir>/reports/` stopped at a prompt, and the coordinator waited for a file that did not come. The coordinator now starts each builder with `--add-dir '<product_repo>/<state_dir>/reports'`, which makes that folder in the main checkout a working directory too. Real sessions of Claude Code 2.1.358 showed on 2026-12-30 that such a write then goes to the auto-mode check, with no prompt. They also showed that two other ways still stop: `--add-dir` with the path of the link, and an `Edit(...)` allow rule for both paths.

- It is only the reports folder, and only for builders. No permission mode, rule, hook or settings file changes.
- `--add-dir` takes more than one folder (cli-reference.md), so every word after it up to the next flag is one. That is why `-n` comes right after it, and not the first message. The quotes keep a path with a space in it one word.
- Claude Code checks that the folder exists (cli-reference.md), and `wf-init` does not make `reports/`, so the coordinator makes it before it starts the builder.
- Claude Code can ask at the start whether to trust the added folder, when the main checkout is not trusted in the builder's kit (permissions.md, "Working directories"). The coordinator leaves that to the owner, as it does every startup question.

Not covered:

- The auto-mode check now decides on these writes, as it already did for a write by the full path. It can still refuse one.
- Where `state_dir` is not under a folder that Claude Code protects, such as `.claude`, a write to `reports/` with the file tools goes through without that check, as an edit in the worktree does (permission-modes.md, "Protected paths"). The template's `state_dir` is under `.claude`.
- Claude Code loads skills, commands and agents from `.claude/` in an added folder (skills.md, "Skills from additional directories"), so from `reports/.claude/`, if someone made one. It loads a `CLAUDE.md` in `reports/` when `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` is set (memory.md), which `claude-kit` does for a project that has a folder of its own for the kit.
- A write by the short path to the rest of the state folder, such as the handoff or a prompt, still stops. So can a `sed -n` that reads a prompt by the short path (seen in 2.1.358).
- A worktree that a session makes for itself, without the coordinator's steps.
- A builder that was started before this change.

**Restarting with the conversation kept.** A running session keeps its old agent text until it restarts, and a fresh start loses what was said. So `wf-start PROJECT --resume` restarts the coordinator, and `wf-start PROJECT --expert --resume` the expert, with `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit <kit> --resume <session id> --agent <agent> --effort high --system-prompt-snapshot off -n <label>`. Without the snapshot flag, Claude Code reuses the system prompt it recorded on the first request until the conversation is compacted (cli-reference.md, "System prompt flags in resumed conversations"). That page does not name agents. The owner's own restart of an expert on 2026-12-28 was the first evidence that the flag works for one. A live look on 2026-12-28 (Claude Code 2.1.358) showed three things: a resumed expert kept its conversation and used the new agent text, the hook gets the id, title and transcript path on startup, resume and `/clear`, and a running conversation is refused. A fresh start stays the default, and is the right one when a session is due for a restart, since a resumed conversation is as full as before. The inbox has no `--resume`: it reads everything again at each start.

- **Finding the conversation.** Every start of a role uses the same name, so `--resume <name>` can match several sessions and open a picker (sessions.md). Only the id is certain. `print_rules.py` gets it at each start, resume, `/clear`, compaction and move to the background, with the title and the transcript's path (hooks.md, "SessionStart input"), and logs all three. `wf-start` reads `session-start.log` in every `plugins/data/pdlc-*` folder of the kit's config folder, since that folder's name differs between an installed plugin and one started with `--plugin-dir`. It takes the newest entry with the role's agent, the role's name, and a transcript that still exists:
  - The agent is exactly the role's `agent_type`, which rules out an advisor or a plain session with the same name. An entry with source `fork` or `clear` and no agent counts too. A role started without `CLAUDE_CODE_DISABLE_AGENT_VIEW=1` can be moved to the background, and Claude Code then goes on in a new session id, for which the hook gets `fork`, the title and no agent. A `/clear` there gives another new id, with `clear`, the title and no agent (both seen in 2.1.358). Without those entries, `wf-start` would take the older conversation, which lacks everything said since. The price is that a plain session that someone gave the role's exact name, and then cleared or moved to the background, counts too.
  - The name is the title, and one of the labels `wf-start` accepts for the role's Rex session. It may end in a number, as in `coderay-coordinator (2)`: Claude Code adds that when another background session has the name (agent-view.md, "Send the session to the background").
  - The transcript is at the logged path, or else at `projects/*/<session id>.jsonl` in the kit's config folder, where sessions.md says that transcripts are. `/cd`, and entering or leaving a worktree that Claude Code made, move the file to another project's folder (worktrees.md, "Transcript location"), and no SessionStart follows.

  It does not read the transcript, whose format is internal (sessions.md), and does not compare folders: a compacted session logs the folder it was in at that moment, and the name still matches after the project's folder was renamed. It prints the time and folder of the entry it takes.
- **None found.** It starts nothing and exits 1. A fresh start or a less certain match in its place would look like the old conversation until the owner missed something in it. The message gives the command for a fresh start, and the one that opens Claude Code's own list. It says first to use a role that is still open in a tab, since either command could open a second one. That matters most at the first use after the upgrade, when the log has no id for a session that is still open.
- **Never opened twice.** Two sessions on one conversation both write to its transcript, and messages can go missing (sessions.md). An open Rex session with the role's label is shown, as in a fresh start. A conversation opened with `--window` or `--split` has no such label, so `wf-start` also asks `claude agents --json`, the supported way to see running sessions (agent-view.md). It lists the sessions of one config folder, so `wf-start` sets `CLAUDE_CONFIG_DIR` and picks the program as `claude-kit` does. It also takes `CLAUDE_CODE_DISABLE_AGENT_VIEW` out of the environment for that command: a role's own shell commands inherit it, and with it `claude agents` and `claude stop` refuse to run (seen in 2.1.358). In such a shell the `claude stop` command it prints unsets the variable too. If the conversation is in the list, or the command fails or prints no list, it starts nothing. The same goes for a listed session with the role's name, by the rule above, whatever its id: that is the role, still running, and the conversation found may be an older copy of its own. One moved to the background before anything was said there has no transcript yet, so only the list shows it. For a session with `kind` `background`, it says to stop it, with `claude stop <id>` for the kit's config folder or `/stop` inside it: there, `/exit` only detaches (agent-view.md, "Attach to a session").

Not covered:

- With agent view turned off for every session, by the setting `disableAgentView`, `claude agents --json` fails, so `--resume` never starts anything. The variable in the caller's environment does no harm: `wf-start` leaves it out for that one command.
- A conversation opened in the moment between the check and the start, or on another computer that shares the config folder.
- Two folders with the same name that are not set up as projects. Their coordinators have the same name too, so `--resume --kit <kit>` in one can find the other's. The printed folder shows it.
- An empty conversation. `/clear` makes the new transcript at once, so after `/clear` and `/exit`, `wf-start` takes a conversation in which nothing was said. Claude Code then answers "No conversation found with session ID", and a fresh start is the way on. To see that a transcript is empty, `wf-start` would have to read its format, and going back to the conversation before the `/clear` would bring back what the owner had just cleared.
- A conversation that lost the role's name. After `/clear NAME` the new session has no name (sessions.md), and after `/rename` and then `/clear` it has the other name. So `--resume` takes the conversation from before it. Plain `/clear` keeps the name.
- A session started while another one with the name is live. Claude Code gives it a changed name, such as `coderay-coordinator-fizzy-squid`, so `--resume` does not find it. A second coordinator opened with `--window` is such a case.
- A background session that has finished and has no process left. It is not in the list (agent-view.md, "List sessions as JSON"), so its conversation can be opened again from agent view beside the resumed one.
- The advisor and the builders. The coordinator starts those, always fresh.

**Never typing into an open prompt.** At a Claude Code prompt, Enter chooses the highlighted answer, usually Yes, so a short message typed into the session could approve a merge. `wf-session send` reads the screen before it types and again before it presses Enter, and stops with exit 1 if either shows a prompt. It looks in the last 8 lines for the words that end each prompt seen in Claude Code 2.1.358: "esc to cancel" (permission, edit, question, plan, folder trust), "esc to reject" (a new MCP server), and "clear your message to answer" (any prompt that opens while the input box holds text). A screen that quotes those words is refused too, which is the safe way to be wrong, and so is a message that quotes them, since it would block itself and later sends. Not covered: a prompt that opens in the moment between a check and the typing or the Enter after it, and menus someone opened by hand, such as `/permissions`, which end with "esc to close".

**Choosing the block.** Without `-b`, Rex uses the focused block, and that can be a shell in another tab, which would run a message as a command. So `wf-session` chooses the block itself, once, when a command starts, and names it in every `rex capture` and `rex send` after that, so a tab opened later cannot take over. It counts only terminal blocks, and asks Rex what runs in front in each (`rex block call ... process`), not the screen, since a shell can still show old Claude output.

- More than one terminal block: every command uses the one where Claude is running. When none runs Claude, or more than one does, it types nothing, prints no screen, lists the blocks and what each runs, and exits 1.
- One terminal block: every command uses it. `wait`, `wait-for`, `tail` and `busy` do not ask what runs there. When a shell is in front, Claude has quit or not started yet, so `send` types only a command that starts Claude, and refuses any other text with exit 1. It types such a command without asking Rex what is in front, so that check can never stop a role from starting. Rex 1.0.1 reports a running bash script as `bash`, so that counts as a shell too.
- A command starts Claude when, split into words the way a shell does, it runs `claude` or `claude-kit`, by the last part of its path, with `--agent` as a word of its own after it. The command is the first word, or it follows a launcher: any first word, then `exec` or `x`, then the command itself, or the launcher's arguments up to a `--` with the command right after it, as in `mise exec -- claude-kit ...`. In front of all that may stand `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1`, exactly so, as in every start command (see "Keeping a role in front"). It may also be missing, since a coordinator that runs older agent text types the commands without it. No other variable may be set, not in front of a launcher or after it either: `PATH`, for one, decides which `claude` runs. So a word with a `=` is never the launcher or the program, not even `CLAUDE_BIN=/opt/bin/claude`, whose last part is `claude`. A text with a new line, a carriage return, `;`, `&` or `|` outside quotes is more than one command, so it does not count, since the shell would run every one. Inside a quoted first message they are fine, and so is a new line at the very end.
- `-b` skips both of these checks, what runs in the block and what the text is, but not the one for an open prompt.
- When Rex cannot list the blocks, or cannot say what one runs when that is needed, that is a failed rex call: exit 1, never "Claude is not running". One block it cannot read, such as one kept open after its program ended, stops every command in a session with several, since it could be the one that runs Claude, and the message names it and `-b`.

Not covered: a session with one terminal block and some other program in front, such as an editor, `ssh` or `tmux`, which gets the text; a one-line sentence that begins with `claude` and has `--agent` later, which passes for a start command, as does one with a `$(...)` in it, which the shell runs; and a program that quits or starts in the moment between the check and the typing.

**Waiting for a session.** `wf-session wait` judges only the screen, and a screen can mislead: a session showing a shell's detail reads as idle while it works, and a done line can be indented, bulleted or scrolled out of view. So whenever a session stops, done or needing an answer, it creates a done file, `<state_dir>/reports/<name>.done`, as its last step, and `wf-session wait-for LABEL FILE [MAX_SECONDS]` blocks until that file exists and the session is idle, by the same two idle readings in a row as `wait`, both taken once the file exists. It then prints the file and the session's last 40 lines. Exit codes match `wait`: 2 on a timeout (default 3600 s), saying whether the file or the two idle readings were missing, and 1 on a failed rex call.

**Reading a state once.** `wf-session state LABEL [LINES]` prints `busy`, `idle` or `prompt`, then the last lines, all from one reading of the screen. An open prompt counts before work in the background. One reading can show a pause between two steps as idle. In every command, LABEL can also be a session ID, and an ID wins over a label that copies it.

## Moving a project

A project is more than its repo: the profile, the registry entry and the coordinator's conversation are outside it. `wf-pull PROJECT --from HOST` moves all of it to this machine over ssh.

- **One project at a time, whole.** Its roles work through the same folders and the same Rex, so they cannot be split over two machines. It copies every root and every git worktree under the home folder. A worktree elsewhere is named and stays.
- **Not a clone, and not a sync.** A clone has no notes, unpushed branches or uncommitted work. Keeping two machines in step would let two coordinators work from one state. So it copies once, and only while no session of the project is open on either machine. It asks `claude agents --json` for each config folder, and stops when that fails. A session counts by its folder or by the project's prefix. A background session that waits for an answer and has no process does not count, since it does nothing until someone opens it again. The copy can take minutes, so it asks again just before it puts the folders in place. The message it prints has the coordinator write everything down first.
- **Nothing changes on the other machine.** The scripts it runs there only read.
- **A copy that is cut short does no harm.** It copies to `<name>.wf-pull-partial`, compares the checksum of every file, and only then puts the folders in place. If that goes wrong, or git shows another commit or other changes here than there, it puts the old folders back. The registry entry comes last, through `wf-init`, since the guard blocks every command while a registered profile is missing or broken. It never copies `profiles.toml`, which names projects this machine does not have.
- **Nothing here is lost.** A folder in the way is renamed. It stops when that folder has a commit, stash, worktree, staged file or file whose content the other machine lacks, in a repo inside it too, since a renamed folder is easy to forget. An older version of a note that git does not hold counts as well: only the owner can say that it is older. A kept worktree goes on with its kept repo. It refuses to replace a folder that holds a registered profile. It keeps a copy of a profile it replaces, and refuses to replace one that protects a folder the incoming profile does not. A conversation that went on in both places is left alone.
- **Paths.** The home folder is replaced in `workflow.toml`, `workflow-rules.md`, git's own files and links. Another repo inside the project, such as one that a saved run keeps, stays exactly as it was. Notes and `decisions.md` stay as written, and the message has the coordinator add a line about it. It takes only plain characters in a path, since rsync hands paths to a shell on the other machine.
- **Two folders it refuses.** The one pdlc runs from, which every project uses, and the beads task list, which is a live database.

`wf-start` in a repo with notes but no profile says that the project may be set up on another machine, before it offers a new setup.

Not covered: what a project keeps outside its folders, such as a database or a schedule. It names each launchd, systemd and crontab entry that holds the project's path. Read deny rules are in the settings, so it says to add them.

## The inbox

The owner runs several projects at once, and a question or a permission prompt can sit unseen in a session. The inbox is one agent, `pdlc:inbox`, to ask "what needs me?". It covers every project in the owner's beads task list, with or without a profile. Approvals stay in each project's own session.

**The parts.** `wf-inbox` does all the reading and prints one report. The agent runs it, ranks what it finds and answers. `wf-start --inbox` opens the agent in a Rex session labelled `inbox`, in the folder that holds `inbox.toml`, so no project's rules load. `inbox.toml` sits beside the registry and holds `kit`, `tasks`, `open_screens`, `closed` and `may_compare` (docs/reference.md has the format). An unknown key is an error, so a misspelled `closed` cannot pass unseen. So is an entry with spaces around it or a character that does not show, since it would match nothing. An error gives the number of the entry and not its text, which could be the path of a protected folder. Labels are compared as the report shows them. A `closed` folder that does not exist is not an error, since a folder can be gone for a while, but the report has a line with its number.

**What it reports.** With no PROJECT: the open issues labelled `human`, `ready-for-human` or `needs-info`, with those that another issue blocks counted apart; the Rex sessions where Claude is running; and the "Waiting on the owner" section of each registered profile's handoff. With one: all of that project's issues that are not closed, its sessions and its handoff. Labels in the task list name the projects, and a label can differ from a session prefix. So an issue is matched to a session only when the label is one of the project's names, or the exact prefix of the session's label. When nothing matches, the report says "no open session", or "open sessions not known" when Rex did not list or describe them all, or `wf-inbox` cannot tell which folder or repo one is in. A report on one project names such sessions apart, since they may belong to it. A session in a protected folder is named there too, but does not turn "no open session" into "not known".

**Read-only in fact.** The text it reads could hold instructions, and a key press at a prompt can approve a merge. So this does not rest on the agent's instructions:

- The agent's only tool is Bash. In a live check (Claude Code 2.1.358, 2026-12-25), `tools: Bash` left no other tool, MCP tools included.
- `hooks/inbox_guard.py`, a PreToolUse hook for Bash and Monitor, lets `pdlc:inbox` run exactly `wf-inbox`, `wf-inbox PROJECT` or `wf-inbox --help`, and refuses all else, a call with `run_in_background` or `dangerouslyDisableSandbox` set included. It skips Claude Code's permission prompt for those three. It goes by the input's `agent_type`, which holds `pdlc:inbox` in a session started with `--agent`, also by the plain name `inbox` (same live check), and in a subagent (hooks.md). For any other agent, or none, it allows the call and prints nothing. So it holds the inbox only while the session keeps its agent, which is why the inbox cannot be moved to the background ("Keeping a role in front"). It is on wherever the plugin is, since a plugin's hook cannot be scoped to one agent, and it fails closed like the protected-folder guard.
- `wf-inbox` runs only `rex session ls`, `rex block ls` and `rex block call ... process`, `beads list` and `beads blocked` with `--readonly --sandbox`, `git rev-parse`, and `wf-session state`. It starts no Rex server and writes no file.

**Which screens it reads.** `wf-inbox` decides this for each session before any capture. It reads a screen only when Claude is the program in front in that block, when a registered profile or a folder under `open_screens` covers the folder Claude runs in, and when neither the session's label nor its folder is on the `closed` list. `closed` is for screens only, as the owner ruled: a closed project's handoff and issues still show in the report. A git worktree counts as part of its main checkout. When that cannot be told, because the session's folder is gone, `git` is not on PATH, or `git` fails inside a repo, the screen is not read, since the repo could be a closed or a protected one. `closed` wins over everything else, and there a difference in upper and lower case does not matter. For any other session it gives the label and folder, and says why the screen was not read. The text of a working session is left out. With no `inbox.toml`, or a broken one, the closed list is not known, so it reads no screen.

**Protected folders.** This check comes before every other one on a session, and before any command runs on its folder. It covers every `[[protected]]` entry in every registered profile. A needle is a folder's name, since a path is refused ([Guards](#guards)). A session whose folder contains a needle, in any case, is not read, and neither is a handoff at such a path. Nor does beads run when the path of the task list holds one. When the registry is missing, or it or a profile is broken, `wf-inbox` cannot tell what is protected, so it reads no screen and no handoff. An empty registry file says that no project is registered.

An entry can name its folder by a variable only, and the rule for every agent and script is that nothing gets at that value. `may_compare` is the one exception, ruled by the owner, for `wf-inbox` alone:

- It reads the value of a variable only when a `[[protected]]` entry names it and the owner has put its name under `may_compare`. That is the owner's decision, one variable at a time. No default, example or message lists one.
- It uses the value only to compare it with session folders, a worktree's main checkout included. The value is in no report, no error and no argument of a command. A session in that folder is reported by its label, without the folder.
- When an entry's variable is not listed, not set or empty, or does not lead to an existing folder by a full path, `wf-inbox` does not know where the folder is. It then reads no screen, leaves out every session's folder, since any of them could be the protected one, and names the variable and its `workflow.toml`. For one that is not listed, it does not say whether it is set.

**Copied text.** Every copied line starts with `  | `, control characters are removed, and names and labels stay on one line, so nothing copied can pass for the report's own words. Claude Code gives a session about 30,000 characters of a command's output and saves the rest to a file (tools-reference.md), which this agent cannot open. So the report stays under 28,000: it shortens screens and handoffs first, and says when it did.

**What it cannot read is a line in the report**, never a silent gap: a missing or broken `inbox.toml`, beads or Rex missing, failing or not answering in time, a session or block Rex cannot describe, a missing or broken registry, a broken profile, and a handoff that is missing or lacks the section. The error text of Rex and beads is not repeated, since it could name a folder. An unexpected error prints its kind and place only.

Not covered:

- A pane that a project's rules close when nobody has put it on the `closed` list. The inbox never loads those rules.
- A handoff or the task list inside a folder known only by a variable, since the value is compared with session folders only. And with a broken or missing registry the needles are not known, so beads then runs on the task list without that check.
- A protected folder's path that copied text already spells out. The owner ruled that the report may show it when a screen, a handoff, an issue title, an issue label or a session label already has it, so copied text is not cleaned. What the script writes itself never holds the value.
- A worktree of a bare repo or of one made with `git init --separate-git-dir`, and a repo or submodule inside another repo's worktree. The first has no main checkout, and for the others `git` does not name it. So only their own folders are compared with the `closed` list and the protected folders.
- A folder inside a repo, when `closed` or a protected variable names it and the session runs in the copy of that folder in a worktree. Only the top of the main checkout is compared. A needle does cover the copy.
- What was on a screen before Claude started there, if it is still in the last 40 lines, and a program that quits between the check and the reading.
- A session where Claude runs under another program that is in front, such as `ssh` or `tmux`: it is not listed.
- A hook in the owner's settings that rewrites commands: the guard sees the command before the rewrite. A shell alias or function named `wf-inbox` runs in place of the script.
- `/fork` or `/subtask` typed in the inbox, and an inbox started by hand without `CLAUDE_CODE_DISABLE_AGENT_VIEW=1` and then moved to the background: the guard lets those run any command ("Keeping a role in front").
- Which Claude account the kit uses. Text from every project goes to that one account, and nothing checks it against a project's rules.
- Other Macs, and how long a session has waited: Rex does not say.

## The expert

The owner sometimes builds in a field they do not know well, and then cannot judge the advisor's questions. A poor answer ends up in a task prompt. `pdlc:expert` is one agent to ask first, on any subject: what is there to decide, what do people usually do, and how sure is that? Two things must not happen: a practice the owner never saw turns into a rule for the build, or a private word from a project leaves the Mac in a web search.

**Two ways to start it.** `wf-start PROJECT --expert "SUBJECT"` opens it in a Rex session labelled `<session_prefix>-expert`, in the product repo, where the owner talks to it. There it lists the decisions the subject brings up, or answers the question in `--prompt`. The advisor can also start it as a helper, with the Agent tool, for one question. A helper does not get the advisor's conversation, apart from what the owner typed there (see "Not covered"), and cannot ask the owner anything, so the message names the rules file and the spec files, and the expert returns its questions with its answer. In a live run the project's rules did not reach the helper by themselves: it had them only after it read the file that the message named. The CLAUDE.md files did not reach it either, which is what `omitClaudeMd` is for. The advisor may do so without asking first, but only when a question for the owner or a task prompt depends on the subject and neither the project's principles file nor the draft has an answer. It tells the owner that it asked. A line in `workflow-rules.md` can forbid it.

**Only for a project that is set up,** since the profile says which folders are protected. `wf-start` refuses any other, also with `--kit`, and so does the agent. There is one expert session for each project. When it is open, `wf-start` goes there and sends nothing: a subject typed into a running session could land in an open prompt. What it prints names the project and the subject, so that `wf-start --expert acme`, with `acme` meant as the project, shows the mistake.

**Its tools are `Read, Write, WebSearch, WebFetch`.** Read is for the spec files, Write for its draft, and the other two for research. No shell, so it cannot run a script, commit or push. It has no search across files, since Read deny rules are only "best-effort" for those tools (permissions.md). No Edit: Write is enough for a short file. No Skill and no Agent tool. A `tools` line also leaves a session no MCP tool, as the live check of the inbox showed.

**What it reads and sends.** In the project it reads only the files in `spec_files`, and the two profile files. Search words, addresses and the questions it puts to a page hold general terms only: no name of a project, a client or a person, and nothing copied from the project. A method or a standard named after a person, such as Cohen's kappa, is a general term and may be in a search. The name of anyone connected with the project may not. A search may hold a general fact about the project, such as who it is for, in general words. It treats pages and spec files as data.

**Three labels.** Established practice needs two sources that do not rest on each other, or one with real authority, each opened, with a link and a quote. Judgment is its own reasoning, or good sources that disagree. Anything it could not open is not verified. WebSearch returns only titles and addresses, and for most pages WebFetch returns the answer of another model that read the page (tools-reference.md), so a quote counts only when the expert asked the page for the exact words behind that claim. It reads a PDF from the copy that WebFetch saves, by page. In a live run the model that reads pages for WebFetch could make nothing of the file, and the expert read 40 of its 49 pages from the copy. For a PDF longer than 10 pages Read needs `pdftoppm` (tools-reference.md).

**The principles file.** One short file for each subject. Every entry is "Open" until the owner decides it. Then it says "Decided by" the owner, with the date. Only a decided entry binds a task prompt or a review, and the top of the file says so, for a role that reads nothing else. In its own session the expert writes the draft, `<state_dir>/reports/expert-<subject>-principles.md`. As a helper it writes nothing and the advisor adds the entry, so two sessions do not write the draft at once. The advisor lands it as `docs/<subject>-principles.md` through a PR, since builders start from `main`, and it then goes at the end of `spec_files`. The advisor then deletes the draft, so that an old draft cannot put old text back over a later decision.

**The owner goes through the coordinator.** The coordinator runs the work and keeps track of what was agreed, but it does not see the expert's session. So for anything that changes the work, such as bringing the draft into the project, or a decision that changes a task, the expert tells the owner to tell the coordinator, not the advisor. The coordinator then has the advisor land the draft. A helper adds no such pointer, since it answers the advisor.

Not covered:

- Nothing blocks a search or an address that breaks the rule on words. It is an instruction. So the docs say not to use the expert on a project where that risk is not acceptable.
- What a search gives away without breaking the rule. Several general facts together can hint at the project. The same advice holds: where that is not acceptable, do not use the expert.
- A protected folder, by pdlc itself. pdlc's guard checks shell commands only. What keeps the expert out is the Read deny rule from setup, and its instructions. A `[[protected]]` entry alone does not block a file read.
- Write could reach other files. Only its instructions limit it to the two in `reports/`.
- In its own session, Claude Code loads the CLAUDE.md files whatever `omitClaudeMd` says (sub-agents.md). So the expert has that text in view without opening it, and only its instructions keep it out of a search. In one live run with such a file loaded, no name or code word from it went into a search. One run does not show that it never will.
- A helper sees more than the advisor's message. In a live run Claude Code also gave it what the owner had typed to the advisor, and the git status, with the branch, the git user's name and the last commit subjects. Only the rule on searches keeps these out of a search.
- The owner's own session and the advisor can still change the draft in the same moment. Each is told to read it right before it writes.
- Whether a quote is really on the page. The expert asks for the exact words, but another model reads the page for it. The owner can open the link.
- In auto mode, Claude Code can block the expert's write. Claude Code shows the owner the block. In a live run the owner typed "yes, go on" in that session, and the write went through. The docs also name `/permissions`, "Recently blocked" (auto-mode-config.md). The expert may say only what is left to do, since Claude Code tells it to leave the block and its reason out.

## Guards

**Protected-folder Bash guard.** Refuses any Bash or Monitor command (both run a shell command) that contains a `needle` (any case) or expands, assigns or prints a `variable` (`$ACME_SEALED_DIR`, `ACME_SEALED_DIR=`, `printenv ACME_SEALED_DIR`, `env | grep ACME_SEALED_DIR`) from any `[[protected]]` entry, in every profile the registry lists. Naming a variable alone, as in `grep -rn ACME_SEALED_DIR src/`, is allowed. The guard misses other ways to get at the value, such as `env > <file>` or `python3 -c` with `os.environ`, even in a command that then opens the folder. The pdlc agents' own rules forbid them; other sessions have no such rule.

- Every registered profile, not just the session's own, so every session is covered whatever folder it starts in.
- A needle is the folder's name. One with a `/` in it or a `~` at the start is an error, as the owner ruled. The guard sees only a command's text, and the same folder can be written there as a full path, with `~` or `$HOME`, through a link, or after a `cd` by its name alone. A path matches only a command that spells it the same way, while the name is in nearly all of them. The message gives the file and the number of the entry, and not the path, since `wf-inbox` prints it.
- A needle matches anywhere in a command, so a common name refuses other commands too: `private` also blocks `ls /private/tmp/x`. A folder with a more distinctive name avoids that.
- When it allows: no registry file, or a registry whose profiles have no `[[protected]]` entries.
- When it blocks every Bash call, with a message naming the file: a registry that lists a profile folder that is missing, any registry or `workflow.toml` that cannot be read or parsed, or a `[[protected]]` entry that is not valid. A guard that errors blocks.
- This block reaches every session on the machine, including unrelated projects (for example, the repo holding the profile moved, or a checkout lacks the profile folder). Accepted, because failing open would be worse. So the message gives the exact fix: for a missing folder, "restore <path>, or run `wf-init --remove <path>` to unregister it"; for a parse error, the file, line and parser message. `wf-init --remove` is part of `wf-init` and tested. Since a blocked Bash tool cannot run `wf-init`, the message says to run it from a plain terminal.
- Gap, stated plainly: on a machine with no registry at all, nothing is protected. `wf-check` catches that. It runs after install, in the coordinator's and the advisor's restart procedures, and before a builder starts work.

**Two layers.** Plugin hooks run only where the plugin is enabled. So the guard is also installed at user level: `wf-init` copies `hooks/protected_bash_guard.py` and `lib/pdlc_profile.py` to `~/.claude/hooks/pdlc/hooks/` and `~/.claude/hooks/pdlc/lib/` (the plugin layout, so one import rule works in both), and `docs/setup.md` says to point the PreToolUse entry for Bash and Monitor in `~/.claude/settings.json` and in each kit's `settings.json` at it, through an absolute path to a Python 3.11+ interpreter. Once it has copied the files, `wf-init --install-guard` judges the settings files `wf-check` checks by default, with the same code (`lib/pdlc_settings.py`), so an entry `wf-check` would fail does not count. When nothing is protected there are no canary calls, so it runs the same harmless call as `wf-check` through each entry instead, and an entry that stops it does not count: one whose interpreter is gone would block every Bash call. It skips that when the registry or a profile is broken, since the guard then blocks every call on purpose. When every file has a working entry, it says nothing needs adding. Otherwise it prints the entry, names the files that lack it, and says what is wrong with an entry that does not work, so nobody adds a second one. With `--python`, an entry that calls another interpreter is one to replace. It names the files it checked, and says that a kit no profile names yet is not among them. With no registry, a broken one, no `claude-kit`, or from a folder that was deleted, it still copies the files and prints the entry, and says what it could not check. The entry it prints sets `"onFailure": "block"`: a hook that cannot start (its interpreter removed, say) is otherwise a non-blocking error, so every Bash call would run unguarded. The plugin's `hooks.json` guard entry sets it too, and `wf-check` fails any guard entry without it.

**Bash and Monitor.** Both run shell commands, so in each file that `wf-check` or `wf-init --install-guard` judges, each of the two must reach a guard entry. One entry can cover both, with the matcher `Bash|Monitor`, `*`, an empty one or none, or each can have its own. When one is left out, `wf-check` fails, `wf-init` lists the file as one to fix, and both name the tool. Every entry that covers either is judged and tried, so a dead one for Monitor cannot hide beside a good one for Bash. From Claude Code 2.1.314 on, a hook with the matcher `Bash` also runs for Monitor commands, and can refuse them (hooks.md, "Match Monitor commands"; not tried live here). pdlc supports 2.1.295 and later, and the scripts do not know which version a config runs, so they ask for both by name.

**Fail closed on interpreter problems.** Without `"onFailure": "block"`, Claude Code blocks only on exit 2; any other non-zero exit, or a hook that cannot start, lets the call run. So the guard checks `sys.version_info >= (3, 11)` first and wraps every import in a `try` that exits 2, and its top-level syntax stays valid on old Python 3 so that check can run. The plugin's own `hooks.json` entry is a second layer, not a replacement. A test fails when the installed copy differs from the plugin source.

**`wf-check`.** For each protected entry, it pipes a canary Bash call (`ls <needle>`, `echo $<variable>`) through the guard exactly as each settings file and the plugin's `hooks.json` invoke it (the same command line), and prints blocked or NOT BLOCKED for each. Exit 1 on any NOT BLOCKED. With no protected entries there is no canary call to refuse, so it runs one harmless call through each guard entry instead, with the same env. An entry that does not let it through fails, with the reason: its interpreter is gone, it refuses, or it times out. With no `--settings`, the settings files are `~/.claude/settings.json` and the `settings.json` of each kit a registered profile names, found with `claude-kit kits`; a kit it cannot find is a failure, so a forgotten flag cannot pass while a kit has no guard. It also fails while a profile still holds a template placeholder: a `workflow.toml` string value that is a whole `<...>`, such as `owner = "<owner>"`, or the `- <rule>` line in `workflow-rules.md`. A `kit` that is still a placeholder fails as one and is not looked up, so the other checks still run. It does not stand in for a live test under each kit with bypassPermissions, so do one after installing the guard.

The `Read(...)` deny rule still goes in the user and kit settings by hand, because a plugin cannot ship one.

**Clean-room guard.** Allows reads only inside the staging folder and writes only to the files passed as `--writable` arguments, and refuses every tool not on its allow list (Read, Glob, Grep, Write, Edit, TodoWrite, WebFetch and WebSearch). So a clean-room session can still reach the web. A `--writable` file may not be one Claude Code reads as configuration or instructions: under `.claude/` only `.claude/skills/` is allowed, and `CLAUDE.md`, `CLAUDE.local.md` and a top-level `.mcp.json` are refused. `wf-stage` installs it in the staging folder's own `.claude/settings.json`.

**`wf-stage`.** Takes a manifest that lists files and folders to copy, `##` sections to extract from a Markdown file (such as one section of SPEC.md), scripts whose output becomes a file, the writable files, and the agent file to install. Pre-flight checks are project-specific, so they live in the profile as a script the manifest names.

**`wf-names`.** A names check any project can set as `names_check`; a project can still name a command of its own. It takes files, so it can check changed files, a commit message or a PR body, and it checks each path as given. For a symbolic link it checks the path the link holds, since git publishes that, and the text of the file it points to, if any. It looks for the words whose keyed hashes are in `lib/forbidden-words.hmac`, with the scanner this repo's own test uses. The key comes from `PDLC_FORBIDDEN_WORDS_KEY` if set, else from `forbidden-words.key` beside the registry, so no agent has to export it. It prints the file and line of a hit, never the name or the key, and only the position of a file whose path holds a name. Exit 0 means every file was read and is clean, 1 means a name was found, and 2 means the check is not complete: no key or the wrong one, a bad or empty list, or a file it cannot read. So a broken setup never passes as clean. It is a backstop: it misses partial words, misspellings, look-alike letters, encoded text, UTF-32, and UTF-16 with no byte-order mark, and it finds only names on the list.

## Out of scope

- tmux or any driver other than Rex.
- Clean-room agent files. Each project keeps its own and names it in its stage manifest.

## Testing

- Each change is red first.
- Covered: guard with no registry, a registry naming a missing profile, a malformed `workflow.toml`, two profiles with protected entries; profile lookup from a root, a subfolder, a worktree, and an unregistered folder; `print_rules.py` for each SessionStart trigger, outside a profile, and with a rules file over 9,000 characters; `wf-check` reporting NOT BLOCKED against a guard that allows; installed copy matches source; `wf-init` on a temp git repo; `wf-stage` building a staging folder from a fixture; `claude plugin validate .` passes.
- `wf-inbox` is tested with a fake `rex` and `beads` that record their arguments, and the real `wf-session` and `git`. Its tests check which screens were captured, and that a protected folder's place is in no output and no argument. `inbox_guard.py` is run as a subprocess, as Claude Code does.
- The agent files are tested as text: a rule is there, and two files that must agree do. That cannot show that a session follows it, so `agents/expert.md` was also tried live.
- `wf-start` is tested with a fake `rex`, `claude-kit` and `claude` on PATH that record their arguments, and with logs and transcripts in temp kit folders. The fake `claude-kit` refuses a start without `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`.
- The command in `docs/setup.md` that links the scripts into `~/bin` is run in a temp home folder, twice and with a script added, and then every script in `bin/` runs through its link.
- `wf-session` is tested with a fake `rex` on PATH that records its arguments and serves a set screen and set blocks, since the real one needs the Rex app.
- **The verify skill** (`.claude/skills/verify/`) covers what the fakes leave open. `verify.py` runs every script in `bin/` and every hook in `hooks/` with the real `git`, `rex`, `beads`, `claude-kit` and `claude`, and checks exit codes and the text that matters to the reader. It runs the scripts of the checkout it sits in, and names that checkout and its commit.
  - All of it happens in one temp folder: a made-up project, its own home folder, and a private Rex server on a socket there. The environment is built from nothing, so no caller's variable leads to a real profile, settings file, key or Rex server. The server, the folder and every command still running are gone at the end, also after Ctrl-C. `--keep` leaves the folder and the server for trying a change by hand.
  - `wf-start` runs with `--dry-run` only. Without it, it types its command into Rex's default shell, which macOS starts through `login`. That brings the real home folder and PATH back, so the real Claude would start. A broken `wf-start` could ignore `--dry-run`, so the private server is full before `wf-start` runs: `verify.py` opens the sessions its checks need, the server takes no more than those (`--max-sessions`, `--max-blocks`), and one more is tried to see that Rex refuses it.
  - `claude` is only asked which sessions run, for `wf-start --resume`: `claude agents --json`, in the temp home folder. That starts no session.
  - Nothing plays Claude, Rex, beads or `claude-kit`. So it does not cover a session with Claude in front (a busy screen, an open prompt, `wf-inbox` reading a screen), a real start by `wf-start`, a conversation that is really resumed, or Claude Code itself running the hooks. `SKILL.md` has the list.
  - A part that cannot run, such as with no Rex, is named, and the exit code is then 2, never 0. CI has none of these programs. So `tests/test_verify_skill.py` checks the runner without them: it fails on a wrong result, reports what is missing, leaves nothing behind, and names every script and hook. A small fake `rex` there records its arguments, to check that the runner talks only to its own server, stops it, and gives a broken `wf-start` no session.
- Run with `python3 -m unittest discover tests`. No dependencies beyond the Python standard library (3.11+ for `tomllib`).
