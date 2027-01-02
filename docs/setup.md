# Setup

How to install pdlc and set up a project. For daily use, see the [user guide](user-guide.md).

## New project? Start here

A kit is a named Claude Code setup, with its own settings, plugins and skills. You choose which one a project uses. Kits come from [claude-kit](https://github.com/malston/claude-kit), a small tool that pdlc needs; its README shows how to make one.

In the project's folder, run this, with one of your kits in place of `<kit>`. Leave `--kit` out to see their names:

```sh
wf-start --kit <kit>
```

It opens the coordinator in Rex, which offers to set the project up and asks you for what it cannot work out ([Set up a project](#set-up-a-project) has the details). If you have not installed pdlc on this computer, or not under that kit, do [step 1](#1-install-the-plugin-in-every-config-a-role-starts-under) and [step 2](#2-install-the-user-level-guard) first.

## Who does what

Most of this page is done for you:

| When | Who | What |
|---|---|---|
| Once per computer, plus once for each new kit | You | Steps 1 and 2: install the plugin and the guard, and have Claude Code ask you before a merge |
| Once per project | You | [Start the coordinator](#set-up-a-project) and answer its questions. If the project has private folders, add the rules that block them |
| Once per project | The coordinator | The rest: it writes the settings, registers the project, and runs the check |
| Optional, once per computer | You | [Set up the inbox](#optional-the-inbox), which shows what every project needs from you |
| Optional, when you want it | You | [Start an expert](#optional-the-expert) on a subject you do not know well. It needs no setup beyond the project's own |

You need Claude Code 2.1.295 or later (the guard entry's `"onFailure": "block"` needs it), `python3` 3.11 or later on PATH, `git`, and a product repo on GitHub. The agents open, review and merge its pull requests with GitHub's `gh` command, so install that and log in with `gh auth login`. You also need two tools:

- [Rex](https://www.superlogical.com/rex), the terminal multiplexer the sessions run in. The coordinator starts, reads and types into the other sessions with its `rex` command.
- [`claude-kit`](https://github.com/malston/claude-kit), a script that starts Claude Code with a named config folder, called a kit. `wf-start`, the advisor and the builders use one. To copy a conversation from one kit to another, you need a version that has `claude-kit move`, and `jq`.

The steps use `<pdlc>` for your clone of this repo, `~/code/pdlc-workflow` if you follow step 1. Step 1 also links the scripts in `<pdlc>/bin/` into `~/bin`, so that you can run them by name in a terminal. Inside a Claude Code session with the plugin enabled, they are on the Bash tool's PATH without that.

## 1. Install the plugin in every config a role starts under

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

pdlc brings no skills of its own. Install the set that the builder and the advisor should use in the same kit, such as [agent-skills](https://github.com/addyosmani/agent-skills). Its README has the steps.

`claude plugin details` should list five agents (advisor, builder, coordinator, expert, inbox) and two hooks (PreToolUse, SessionStart). A marketplace added from a local path loads its relative-path plugins in place (code.claude.com/docs/en/plugins/loading.md), and `claude plugin list`, run with the same `CLAUDE_CONFIG_DIR`, shows the plugin "Read from" `<pdlc>`. So an edit there takes effect at the next session start or `/reload-plugins`, with no reinstall.

You run some of the scripts from a terminal: `wf-start` starts a project's coordinator, its expert, or the inbox, `wf-pull` [moves a project here from another machine](#moving-a-project-to-another-machine), and the steps below use `wf-init` and `wf-check`. Link them all into `~/bin` with one command, once per computer:

```sh
mkdir -p ~/bin && ln -sf <pdlc>/bin/wf-* ~/bin/
```

You can run it again at any time. It adds a script that came later, points a link from an old clone to this one, and leaves your other files in `~/bin` alone. If `~/bin` holds a file of your own with the name of one of these scripts, the link replaces it.

`~/bin` must be on your PATH. If `wf-start --help` says that the command is not found, add `export PATH="$HOME/bin:$PATH"` to your shell's startup file, such as `~/.zshrc`, and open a new terminal.

## 2. Install the user-level guard

Plugin hooks run only where the plugin is enabled, so the protected-folder guard is also installed at user level:

```sh
wf-init --install-guard
```

It copies the guard to `$PDLC_HOME/hooks/pdlc/` (`$PDLC_HOME` defaults to `~/.claude`). Then it checks `~/.claude/settings.json` and the `settings.json` of each kit a registered profile names for a PreToolUse entry that runs the guard. If one lacks it, or it could not check them all, it prints the entry and says where to add it: the `"PreToolUse"` list under `"hooks"`. If an entry is there but does not work, or covers only one of the Bash and Monitor tools, it says what to fix. If every file has a working entry, it says nothing needs adding.

The entry has your home folder as `~/`, so the same `settings.json` also works on a computer where that folder has another path. If a working entry spells the folder out, `wf-init` says so and prints the entry to use if you share the file. See [Sharing settings between computers](#sharing-settings-between-computers).

A kit that no profile names yet is not checked, and that includes the kit for your first project. Its `settings.json` needs the entry too. If the entry was not printed, copy it from a file that has it.

The file needs this shape. If `"hooks"` or `"PreToolUse"` is missing, add it next to the keys already there:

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

### Have Claude Code ask before a merge

The coordinator merges only after your yes, but that is an instruction, and a session can misread you. This rule makes Claude Code itself ask you before the merge command runs, in auto mode too. Add it to the same settings files. If `"permissions"` or `"ask"` is already there, add to it:

```json
{
  "permissions": {
    "ask": ["Bash(gh pr merge *)"]
  }
}
```

If a hook in that config rewrites shell commands, add the rewritten command too, because Claude Code checks the rule against what the hook returns. For example, [RTK](https://github.com/rtk-ai/rtk) turns `gh pr merge` into `rtk gh pr merge`, and then the rule above never matches. For RTK, add `"Bash(rtk gh pr merge *)"` to the list.

`wf-check` does not check this rule. To try it, start `claude --permission-mode auto` under each config (`claude-kit <kit> --permission-mode auto` for a kit) in a repo on GitHub, and ask it to run `gh pr merge 999999 --merge`, a pull request that does not exist. You should see a prompt that names the rule. Press Esc to decline it. If the command runs without a prompt and fails, the rule did not match. Do not leave the number out: `gh` then uses the current branch's pull request.

An `ask` rule wins over an `allow` rule for the same command. It matches the command as it is written, so a merge through `gh api`, or with an option before `pr`, such as `gh -R <repo> pr merge`, gets past it (code.claude.com/docs/en/permissions.md). Keep a ruleset on GitHub that requires the checks you rely on.

## Set up a project

In the project's folder, run `wf-start --kit <kit>`, with a kit from step 1. It opens the coordinator in Rex and has it run its restart procedure. When the project isn't set up yet, the coordinator offers to do steps 3 to 5 below. Before it reads the repo, it asks whether any folder must stay closed to every session, and waits while you add the rules for it. Then it works out what it can, asks you for the rest, and shows you the result. At the end it asks whether there is a subject in the project that you do not know well, for [the expert](#optional-the-expert).

Two things stay with you, because the coordinator leaves anything that names a private folder to you:

- the `[[protected]]` entries in `workflow.toml` (step 3) and the Read deny rules (step 4)
- the live test of the guard, in step 5

The coordinator starts the advisor and the builders itself, so you can skip step 6. The steps are here in full for when you want to do it by hand, or to check what the coordinator did.

## 3. Set up each project

```sh
wf-init --profile <profile folder> --root <product repo> [--root <folder> ...]
```

The profile folder lives outside the product repo, so nothing in it can ship with the product. The first `--root` is the product repo; add any other folder a session for this project starts in. Until the placeholders are filled in, `wf-check` fails for every project on the machine. To avoid that, write `workflow.toml` and `workflow-rules.md` in the profile folder first, from the files in `templates/`: `wf-init` keeps files that are already there. Fill in `product_repo` and `decision_log` too, which `wf-init` does only in a file it creates.

Fill in the profile:

1. Fill in every `<...>` placeholder in `workflow.toml`.
2. Set the project's commands under `[commands]`. The agents run `test` and `lint` on every code task. Leave `""` for a command the project does not have.
3. Point `spec_files` at files the product repo has, in priority order: the first one wins. The agents expect a spec, a task list with each task's acceptance criteria, and a plan. If security matters in this project, write down its principles. This step is the owner's, since only the owner can say which risks are acceptable. Copy `templates/security-principles.md` to `docs/security-principles.md` in the product repo (make `docs/` if it is not there) and fill it in. Copy each line under "What always needs the owner" into `workflow-rules.md` too, since every session sees that file. Then get the file onto `main` on GitHub, since builders start from there, and add it to the end of `spec_files`. Don't name it `SECURITY.md`: GitHub shows a file with that name as the repo's security policy. In a public repo anyone can read this file, so leave out anything you would not publish.
4. Write the project's hard rules in `workflow-rules.md`, at most 9,000 characters. If they name a pane that must not be read, and you use [the inbox](#optional-the-inbox), put that pane's session label or folder on the `closed` list in `inbox.toml` too: the inbox does not load a project's rules.
5. Give the project a `session_prefix` no other project uses, since its Rex session labels and builder worktree names are built from it. The project folder's name is a good choice.
6. For each folder no session may open, uncomment the `[[protected]]` block in `workflow.toml` and fill it in, one block per folder. `needle` is the folder's name, such as `acme-sealed`, not its path: a path is refused, and until it is fixed the guard blocks every Bash call. The guard refuses any command that has the name anywhere in it, so a common name such as `private` also stops commands that have nothing to do with the folder. With no entries nothing is protected, and `wf-check` still passes when each guard entry works ("no protected entries, so each guard entry gets one harmless call, which it must let through").

Give the product repo a `verify` skill at `.claude/skills/verify/SKILL.md`: the steps that build the app, run it, and check what it shows. The builder and the advisor follow it on every change to what the app does, or to the skill itself. Without one, they report that nobody ran the app. The coordinator offers to make writing it the project's first task.

- It runs the app, not only the test suite, which the agents run anyway.
- It is quick and makes no paid calls. Claude Code tells a session that starts with the skill in place to run it before each commit, except for changes to docs or tests (code.claude.com/docs/en/skills.md).
- It is committed to `main`, because each builder works in a new worktree of `main`.
- It works from the command line and in a new worktree. The builder and the advisor have no MCP tools, such as a browser's, and a new worktree has none of the files git ignores, such as installed packages, so the skill says how to set those up.
- Claude can start it: leave `disable-model-invocation` out of its frontmatter.

`wf-check` finds a placeholder you missed, but not an empty command, a spec file that does not exist, or a placeholder left in `docs/security-principles.md`. ["Profiles"](reference.md#profiles) has the format; `wf-init --help` has the details.

## 4. Add the Read deny rule by hand

A plugin cannot ship `permissions.deny`, and the Bash guard sees only command text. For each `[[protected]]` entry from step 3, add a deny rule for its folder to the settings files from step 2:

```json
{
  "permissions": {
    "deny": ["Read(~/<folder>/**)"]
  }
}
```

`~/` starts at your home folder, and two leading slashes, `//Users/...`, make an absolute path. Use one of those two forms: a single leading `/` is relative to the settings file's location, so in `~/.claude/settings.json` it means `~/.claude/...` (code.claude.com/docs/en/permissions.md). The rule also covers Edit and Write on that path, but not NotebookEdit, and a script can still open the folder, so the agents keep the rule themselves.

## 5. Check

```sh
wf-check
```

It checks `~/.claude/settings.json`, the `settings.json` of each kit a profile names (`kit` in `workflow.toml`, found with `claude-kit kits`) and the plugin's `hooks.json`. A kit no profile names, such as a separate coordinator kit, needs `--settings <file>`. `--settings` replaces the default files, so name every file to check: `~/.claude/settings.json` and each kit's. It names each guard entry it runs, with the results below it, and ends with `wf-check: all checks passed`. A line that says FAIL, NOT BLOCKED or ERROR is a problem, and it then exits 1. The coordinator and the advisor run it again at every restart, and a builder before it starts.

`wf-check` runs the guard itself, not through Claude Code. So when a profile has a `[[protected]]` entry, also do one live test under each config: start `claude --permission-mode bypassPermissions` in a shell where `CLAUDE_CONFIG_DIR` is not set (`claude-kit <kit> --permission-mode bypassPermissions` for a kit) and ask it to run `ls <needle>`. It passes only when the guard's own message appears, "Refused: this command names a protected folder". Claude declining by itself, or "No such file or directory", does not show that the guard ran.

## 6. Start each role

You only need this to start a role by hand. `wf-start` starts the coordinator (`wf-start --help` has its options). The coordinator starts the advisor when you give it work and no advisor is running, and it starts each builder.

The coordinator drives the other sessions through Rex, so start each role in a Rex session, in a folder the profile covers. Open a shell there with `rex new`, then start Claude in that shell. `<prefix>` is `session_prefix` and `<kit>` is `kit` in `workflow.toml`.

For the coordinator:

```sh
rex new <prefix>-coordinator -c <product repo>
```

In the shell that opened:

```sh
env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent pdlc:coordinator --effort high -n <prefix>-coordinator
```

For the advisor:

```sh
rex new <prefix>-advisor -c <product repo>
```

In the shell that opened:

```sh
env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit <kit> --agent pdlc:advisor --effort high -n <prefix>-advisor
```

`env CLAUDE_CODE_DISABLE_AGENT_VIEW=1` is on each command so that the session cannot be moved to the background. One press of the left arrow does that otherwise, and the role then loses its limits and its instructions. Your other sessions are not affected.

`--effort high` is on each command because Claude Code ignores an agent's own `effort` setting when the agent is the main session (seen with Claude Code 2.1.347). If the coordinator starts under a kit, use `claude-kit <kit>` in place of `claude` there too. If your shell's startup files set `CLAUDE_CONFIG_DIR`, the coordinator's plain `claude` starts under that config. The coordinator starts each builder itself, one per task, in a worktree of its own ([`agents/coordinator.md`](../agents/coordinator.md), "Driving sessions").

To restart a role, quit Claude with `/exit` and run its command again in the same shell. For a coordinator started with `wf-start`, that command is `wf-start <prefix> --here`, or `wf-start <prefix> --resume --here` to keep its conversation. If you gave it a `--kit`, give it again.

`python3 --version` in that shell must print 3.11 or later, or the project rules do not load and the guard refuses every Bash call. Do not pass the start command to `rex new` itself. A command started that way can find an older Python, because a system folder comes before your version manager's in PATH. This happens with mise when the Rex server was started from a shell where mise was already active. If the shell finds an older version too, put the version manager's own launcher in front of `claude-kit` or `claude`, for example `env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 mise exec -- claude-kit <kit> ...`.

## 7. Run the first task

The coordinator does nothing until you type a message. Follow "Before your first task" and the steps after it in the [user guide](user-guide.md).

## Optional: a weekly upkeep report

A scheduled session can look for dead code, flaky or slow tests, stale docs and old dependencies once a week, and write a report of at most five proposed tasks. It changes no code. At its next restart the coordinator tells the owner about the report, and the owner picks what becomes a task. Each report ends with the earlier proposals that are still open, until the owner picks them or turns them down.

Set it up in the Claude desktop app, once per project, on the computer where the project's coordinator runs. The state folder is not shared between computers, so a report made elsewhere would miss the coordinator's notes, and the coordinator would not see it. The app starts sessions under your main config, `~/.claude`, unless your shell profile sets `CLAUDE_CONFIG_DIR`, so that config needs the plugin, the guard entry and the project's Read deny rules (steps 1, 2 and 4).

1. In the **Code** tab, open **Scheduled** and start a new task. Name it after the project, for example `coderay-upkeep`.
2. Paste all of `templates/upkeep.md` as the instructions.
3. Turn on **Only on this computer** under **Advanced settings**, or choose **Local** if the app asks. A cloud task has none of your user-level plugins or settings, so it would have no guard and no profile.
4. Pick the product repo as the folder, **Auto** as the permission mode, and **Weekly** as the schedule. Leave **Worktree** off (the switch is in the task's **Edit** form, once the task exists): the report goes in the state folder, which git ignores, so a new worktree does not have it.
5. Click **Run now** once. Check that a report is in `<state_dir>/reports/`, and that `git status` in the product repo shows nothing new. If the run stops at a permission prompt, open it from the task's **History** list and answer there.

The task runs only while the app is open and the computer is awake. After a missed week, the app starts one catch-up run (code.claude.com/docs/en/desktop-scheduled-tasks.md).

The app keeps its own copy of the prompt. When `templates/upkeep.md` changes, paste it in again. When you remove the project from pdlc, delete the task too.

## Optional: the expert

If a project is about something you do not know well, an expert can tell you what there is to decide, what people usually do, and how sure that is. It searches the web and gives its sources. It only advises.

**Do not use the expert on a project where a private word in a web search is not acceptable.** It reads the project's `spec_files`, and it is told to search in general terms only, with no names and nothing copied from the project. But that is an instruction, and nothing blocks a search that breaks it. A method or a standard named after a person, such as Cohen's kappa, is a general term and may be in a search. The name of anyone connected with the project may not. A search may hold general facts about the project, such as who it is for, in general words. Several of them together can hint at the project. If that is not acceptable either, do not use the expert there. To keep the advisor from asking the expert in such a project too, write a line in `workflow-rules.md` that says so, for example `- Never use pdlc:expert in this project.`

Before you open the expert on a sensitive project, check your personal and project CLAUDE.md files for names: Claude Code loads them into its session. They are left out when the advisor starts it.

It needs a project that is set up. If the project has protected folders, check that their Read deny rule (step 4) is in the settings of the project's kit: the expert reads files without a shell, so the guard does not see it.

1. In a terminal, run `wf-start <prefix> --expert "SUBJECT"`. It opens in Rex and lists the decisions the subject will bring up, with the usual practice for each. To ask one question instead, add `--prompt "QUESTION"`.
2. Read the list, ask what you want, and tell the expert what you decide. It writes a draft, `expert-<subject>-principles.md`, in the state folder's `reports/`. Every entry is "Open" until you say what you decided. Only decided entries are rules for the build.
3. To make the draft part of the project, ask the coordinator to have the advisor land it. The advisor puts it in the product repo as `docs/<subject>-principles.md`, through a pull request. You say yes to the push and to the merge, as always. Read it first: in a public repo anyone can.
4. Once it is on `main`, the advisor adds the file to the end of `spec_files` in `workflow.toml` and deletes the draft. From then on it uses the decided entries for task prompts and reviews.

A project has one expert session. To start on another subject, name it there. The advisor can also ask the expert one question by itself, when a question for you or a task depends on the subject, and neither the file nor the draft has an answer. It then tells you what it asked and what came back.

Each run uses your Claude plan.

## Optional: the inbox

The inbox is one read-only session that lists what every project needs from you: sessions stopped at a prompt, questions from your coordinators, and issues that wait for you in a [beads](https://github.com/gastownhall/beads) task list. It needs the `beads` command on your PATH.

1. Create `inbox.toml` in the folder that holds your registry, `~/.config/pdlc/` by default:

   ```toml
   kit = "<kit>"
   tasks = "<folder of your beads task list>"
   ```

   Choose the kit with care: text from every project goes to the Claude account behind that kit, screens, handoffs and issue titles included. If one project's rules keep its data out of an account, use a kit on another one, or put that project's sessions on the `closed` list. `closed` covers screens only, not handoffs or issues. The same goes for `wf-start --inbox --kit <name>`, which overrides the file.

2. It reads the screens of sessions in projects that pdlc is set up for, and no others. It needs the registry, `profiles.toml`, beside `inbox.toml`: if no project is set up yet, create that file and leave it empty. To let it read more, list folders: `open_screens = ["~/code/<folder>"]`.
3. To keep a session closed to it, list its label or folder: `closed = ["<session label>", "~/<folder>"]`. Do this for every pane that a project's `workflow-rules.md` says must not be read, since the inbox does not load those rules.
4. If a project has a `[[protected]]` entry with a `variable`, the inbox reads no screen at all until it can tell where that folder is. It says so, and names the variable. Putting that name under `may_compare` is your decision, one variable at a time. It lets the `wf-inbox` script, and no agent, look the folder up, only to stay out of it. Write the variable's name, never the folder itself. The variable must also be set in the shell the inbox starts in, and lead to a folder that exists.
5. Run `wf-start --inbox`. The first time, Claude Code may ask whether you trust that folder. Then ask it anything in the [user guide](user-guide.md#see-what-every-project-needs).

It covers only the computer it runs on, and that computer's copy of the task list. [Reference](reference.md#the-inbox) has the format of the file.

## Adding another project

The clone in step 1 and the guard copy in step 2 are made once per machine. The plugin install, the guard entry and the merge rule are done once per config, not once per project. When the plugin is already installed in every config the new project's roles start under, and the guard entry and the merge rule are already in each of their `settings.json` files, [start its coordinator](#set-up-a-project) and let it do the setup. To do it by hand, follow steps 3 to 7:

1. Run `wf-init --profile` for the new repo and fill in its profile (step 3).
2. Add a Read deny rule for each of its `[[protected]]` entries to every settings file from step 2 (step 4). Skip this when the project protects no folder.
3. Run `wf-check` (step 5).
4. Start the roles with step 6's commands, using the new profile's `session_prefix` and `kit`, and run the first task (step 7).

If a role for the new project starts under a config that is missing the plugin, the guard entry or the merge rule, set that config up first: install the plugin there (step 1), add the guard entry and the merge rule to its `settings.json` (step 2), and add the Read deny rule for every project's `[[protected]]` entries to it (step 4). `wf-check` does not check deny rules or the merge rule, so a missed one shows up nowhere.

## Sharing settings between computers

You can keep a `settings.json` in git and use it on several computers, also when your home folder has another path there, such as `/Users/sam` on one and `/home/sam` on another. The file brings the guard entry along, but not the files the entry runs.

### What a new computer needs

Do this in a plain terminal, before you start Claude Code there. Until it is done, the entry may block every Bash call:

1. Clone this repo, and run `claude plugin marketplace add` and `claude plugin install` for each kit, as in [step 1](#1-install-the-plugin-in-every-config-a-role-starts-under).
2. Run `<pdlc>/bin/wf-init --install-guard`. It puts the guard's files in place.
3. Set up a profile for each project, as in [step 3](#3-set-up-each-project). **Until a project's profile is registered on that computer, nothing is protected there**, even though the guard is installed.
4. Run `<pdlc>/bin/wf-check`.

### When every Bash call is refused

If Claude Code refuses every Bash call with one of these messages, the entry names a file that this computer does not have:

- `failed; blocking because onFailure is "block"`: the Python is missing.
- `can't open file '...protected_bash_guard.py'`: the Python is there, but the guard is not.

A Claude session cannot run the scripts then, so do this in a plain terminal:

1. Run `<pdlc>/bin/wf-init --install-guard`.
2. A file marked `has the guard entry` needs no change: the missing files are back. In each file that it says to fix, replace the guard entry with the one it printed. Do not add a second entry. If the message was about the Python, first read [Keep Python at the same place](#keep-python-at-the-same-place): the printed entry calls this computer's own Python, and in a shared file it blocks every Bash call on a computer that lacks it.
3. It does not check the file of a kit that no profile on this computer uses yet. With no profile at all, it checks no kit, and says to add the entry to each kit you will use. Look in the file of each kit that you start Claude Code under: if its guard entry is the same as the printed one, leave it. If not, replace it.
4. Run `<pdlc>/bin/wf-check`. On a computer with no profile yet it still fails, and says that there is no registry.

### Keep Python at the same place

The entry names one Python, so that Python must be at the same place on each computer, or at the same place under each home folder. If it is not, run `wf-init --install-guard --python <path>` with a path that all of them have, and use that entry. On a computer where that Python is missing, the entry blocks every Bash call.

If no path fits them all, such as on a Mac and a Linux computer, make a link at the same place under each home folder: `mkdir -p ~/pdlc-python && ln -s <that computer's Python 3.11 or later> ~/pdlc-python/python3`. Then run `wf-init --install-guard --python ~/pdlc-python/python3`. The entry keeps the path of the link.

### The path of the plugin

`claude plugin marketplace add` writes this computer's path of the clone, for `pdlc-local`, into `settings.json`. In a shared file, the other computers see that path too:

- If the path does not exist there, it can stay. The plugin still loads from the clone that you added on that computer.
- If the path does exist there and holds another clone, the next session switches to that one. Keep one clone per computer, or keep the clones at the same path.

Both were seen with Claude Code 2.1.358.

## Removing or moving a project

Unregister a profile folder before you delete or move it:

```sh
wf-init --remove <profile folder>
```

If a registered profile folder is missing, the guard blocks every Bash call in every session that runs it, whatever the project. To fix that, restore the folder, or run the command above from a plain terminal.

`--remove` changes only the registry. The guard stops protecting that project's `[[protected]]` folders, and the profile folder, the state folder and the Read deny rules stay until you delete them. After a move, run `wf-init --profile` with the new folder and the same roots, and correct any path in `workflow.toml` that pointed into the old one, such as `decision_log` or a command.

If the product repo moves, its sessions stop finding the profile, and the coordinator offers to set the project up as if it were new. Say no. Set `product_repo` in `workflow.toml` to the new path, then run `wf-init --profile` with the same profile folder and the new roots. Also fix any command in `workflow.toml` and any Read deny rule that holds the old path. If the project has a weekly upkeep task, pick the new folder in the task's **Edit** form.

## Moving a project to another machine

To go on with a project on another machine, run `wf-pull` there. It copies the repo with its worktrees and notes, the profile, and the coordinator's conversation. Copying only the repo is not enough, and copying the whole `~/.config/pdlc` folder is a trap: its `profiles.toml` names projects the new machine does not have, and then the guard blocks every command.

The new machine needs pdlc, set up with steps 1 and 2 above, the kit the project uses, and `ssh` to the old machine with no password prompt. A startup file there, such as `~/.zshenv`, must print nothing when no terminal is open. Both machines need `claude-kit` with that kit. Its folder can differ. A command over `ssh` gets a short `PATH`, so `wf-pull` also looks for `claude-kit` in `~/bin`, `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`.

Run this on the new machine, in a terminal, with the name `ssh` knows the old machine by:

```sh
wf-pull <project> --from <old machine> --start
```

It has the coordinator there write everything down, shows you the open sessions, and asks once before it closes them. After your yes it looks at them again: if one is at work, or a new one is open, it closes nothing and says so. Then it copies the project, compares every file and starts it here. It closes only the sessions of the project's own roles: the name starts with the project's prefix and a dash, and the folder is in the project. If another session is open in the project's folders, or has a name that starts the same way, such as one of a project in a folder inside this one, it names that one and stops. It does the same when a session does not run in the Rex session with its name, or when Claude Code does not say whether it is at work. Close it yourself, and run the command again. If a session there asks something, it shows you the question, or only names the session when `wf-pull` does not see the question on its screen: answer it on the old machine. If it loses the connection or cannot read a screen while it waits for the coordinator there, it says so and keeps trying for a minute from the first failed look. This needs Rex on both machines.

If your beads task list on the old machine has issues of the project, the question names that too. After your yes, `wf-pull` runs `bd dolt pull` and `bd dolt push` there, which sends your other projects' changes too, and `bd dolt pull` here. It does not send changes that are only in the list on the new machine. Both lists need a remote: without one, `wf-pull` stops before it sends the message. It shows what `bd` prints, so look for a line such as "skipping push". After the sync it compares the two lists. If an issue of the project did not arrive, it names it and copies nothing. It cannot see that a new label, comment or link between issues did not arrive, nor a change to an issue that was changed later on the new machine. To move the project without the task list, leave out `--start`.

What would stop the move is checked before it sends the message, as far as it can be. Some things show only later, such as a task list that does not sync, a lost connection or a full disk. The sessions on the old machine can be closed by then. If a failure stops it while it closes them, it says which ones are closed already. Nothing is lost: run the same command again.

If you moved the project away from the new machine before, the coordinator's Rex session can still be open there, with only a shell in it: `--start` ends no Rex session. Then `wf-start` opens nothing at the end. It names that session and the command to run in it, `wf-start <project> --resume --here`.

To do the steps yourself, leave out `--start`:

1. On the new machine, run `wf-pull <project> --from <old machine>`, with the name `ssh` knows the old machine by. If you run it on the old machine by mistake, it says so and changes nothing. While the project is open there, it copies nothing and prints a message. A session in any of the project's worktrees counts, also in one outside the home folder.
2. Paste that message into the project's coordinator on the old machine. It writes everything down, and says which sessions to close. Close them with `/exit`.
3. Run the same command again. It copies the project, compares every file and prints the `wf-start` command to go on with.

Go on with the project on the new machine only. The old copy stays until you delete it.

- **A folder that is already there.** `wf-pull` keeps it as `<name>.before-pull`. If it has commits or files that the old machine does not have, `wf-pull` names them and stops. An older version of your notes counts too. So when it names `handoff.md`, `carry-forward.md` or `rulings.md`, compare the two before you copy yours to the old machine: yours can be the older one. There is one exception. With `--start`, the coordinator on the old machine updates `handoff.md`, `carry-forward.md` and `rulings.md` during the move. If yours were the same until then, and you did not change them since, they do not stop it, and they stay in the kept folder. If a run stops after that update, the next one cannot tell, and your older notes stop it. If you do not need what it names, rename the folder and run `wf-pull` again. If the profile protects a folder, the kept folder may hold a copy of it that your Read deny rule does not cover. `wf-pull` then says so: add a rule for the kept folder ([step 4](#4-add-the-read-deny-rule-by-hand)), or delete it from a plain terminal.
- **If it stops, or you stop it.** Until the project's folders are in place, everything on the new machine stays as it was, or is put back. That holds for Ctrl+C and a closed window too. Only your task list is not put back: with `--start` it can be up to date on the new machine already, and it stays so. Once the folders are in place, `wf-pull` says what is in place, which old folders it kept and what is missing. Nothing protects the project until it is registered, so start no session in it. In both cases, run the same command again. It also stops when something on the old machine changes while it copies. It names what changed, and the next run brings the new version.
- **A conversation under another kit.** If the coordinator on the old machine last ran under another kit than the project's own, `wf-pull` stops and names both conversations. It says how to go on with either. A copy of the newer one under the project's kit goes to that kit's Claude account, so you decide. With `--start`, it also stops when the coordinator that is open there has another conversation than the one it would move.
- **Another project on the new machine.** `wf-pull` stops when the profile's folder there belongs to another project, or when a folder of the project already has another profile. It names both, and gives the `wf-init --remove` command for an entry you do not need.
- **A link in the profile.** If a folder in the profile on the new machine is a link, `wf-pull` does not write through it. Put a folder in its place. It also stops when there is a file where the profile's folder goes: rename that file.
- **A git remote.** Its address stays as it is. Only a remote that is a folder in the old home folder gets the new home folder.
- **A link that git holds.** `wf-pull` leaves it as it is. It names each one that points into the old home folder, so that you can correct it in git.
- **A scheduled job.** It keeps running on the old machine. `wf-pull` names the ones it finds. Do not start one on both.
- **What is not copied.** Folders the project's tools make again, such as `.venv` and `node_modules`, unless git holds them. No git data is left out, in a `.git` folder or in a bare repo, apart from the files of git's file monitor. Another repo inside the project, such as a saved run, is copied whole, those folders included. Only a repo inside a folder that is left out, such as `.venv`, is not copied, and `wf-pull` names it. Also not copied: a Read deny rule ([step 4](#4-add-the-read-deny-rule-by-hand)), and anything the project keeps outside its folders.
- **The rules.** Read `workflow-rules.md` after the move. `wf-pull` corrects the home folder in it, but a rule about the old machine may not be true on the new one.
- **Two folders it refuses.** The one pdlc runs from, and the one with your beads task list. Every project uses them, so bring them up to date with git and beads.

To see what it would copy, add `--dry-run`. It copies nothing. A real run checks more, so it can still stop: at a file in the profile, at a conversation that went on in both places, or at something that changed while it copied. With `--start`, it also lists the sessions it would close, and closes none.

## Upgrades

Every config loads the plugin from `<pdlc>`, so upgrading means updating that folder. Do it between tasks, with nothing in flight.

1. Pull the new version: `git -C <pdlc> pull`.
2. Run the link command from [step 1](#1-install-the-plugin-in-every-config-a-role-starts-under) again, in case the new version has a new script. Then run `wf-check`. If it says an installed guard copy differs from the plugin, run `wf-init --install-guard` and check again. The guard entries already point at the installed copy, so they stay as they are. An entry from an older version, with the full path of your home folder in it, keeps working too. Change it only if you share the file with a computer where that path differs: `wf-init --install-guard` prints the entry to use. If your settings files do not have the rule that asks before a merge, [add it](#have-claude-code-ask-before-a-merge).
3. Run `wf-init --profile` again for each project, with the same profile folder and roots as before. Both are listed in `~/.config/pdlc/profiles.toml`. Give every root, since a root you leave out is dropped. It adds what a newer version needs, such as a line that keeps the state folder out of git, and never overwrites a profile or state file.
4. Compare each profile's `workflow.toml` with `templates/workflow.toml` for keys the new version added. `wf-check` fails, naming the key, on a key the new version no longer knows. If the project has no verify skill that runs the app, write one: [Set up each project](#3-set-up-each-project) says what it must do.
5. Restart the running sessions so they pick up the new agent text. The coordinator and the expert can keep their conversation: quit Claude with `/exit`, then run `wf-start <prefix> --resume --here` in the same shell, or `wf-start <prefix> --expert --resume --here`. If you started it with a `--kit`, give it again. Without it, `wf-start` looks under the project's own kit, and finds no conversation or an older one. `wf-start` knows only conversations started, resumed, cleared or compacted since the version that added `--resume`. For an older one, it prints the command to pick it from Claude Code's own list. The advisor and the builders start fresh. A session started with a command after `rex new ... --` has no shell to go back to, so end it with `rex kill <label>` and start it again as in [Start each role](#6-start-each-role). The hook scripts and `bin/` scripts run from `<pdlc>` on every call, so those change at once, even in a session that has not restarted. A change to `hooks/hooks.json` itself (a new hook or matcher) takes effect only at the next session start or `/reload-plugins`.

All of this rests on each config loading the plugin in place from `<pdlc>`, as the docs say. A live check confirmed it on Claude Code 2.1.347: the agent text, `bin/` and the hooks all came from `<pdlc>`, though the install record names a copy under `plugins/cache/`.

At its next restart, the coordinator writes the new plugin commit into `handoff.md`, and adds a decision log entry when the plugin commit changed mid-milestone and the agent files changed.
