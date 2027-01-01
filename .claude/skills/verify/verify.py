#!/usr/bin/env python3
"""Run this checkout's scripts and hooks for real, and check what they print.

Use it after a change to bin/, hooks/, lib/ or templates/. It makes a made-up
project in a temp folder, with its own home folder and its own Rex server, runs
every script and hook there, and removes it all. The real git, rex, beads, claude-kit
and claude take part, and nothing plays any of them. claude is only asked which
sessions run, in the temp home folder: no Claude session starts. SKILL.md beside
this file says what it does not cover; `--help` has the options.
"""

import sys

if sys.version_info < (3, 11):
    sys.stderr.write("verify needs Python 3.11 or later, found %d.%d.\n" % tuple(sys.version_info[:2]))
    sys.exit(2)

import argparse  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from collections import namedtuple  # noqa: E402
from pathlib import Path  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
PROGRAMS = ("git", "claude-kit", "claude", "beads", "rex")
COMMAND_LIMIT = 60  # seconds for one command
WAIT_LIMIT = 10  # seconds for something to show up
SOCKET_PATH_LIMIT = 103  # bytes, on macOS
FAILED, INCOMPLETE, INTERRUPTED = 1, 2, 130  # exit codes
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

# The installed guard in the guard entry that wf-init prints.
GUARD_WORD = "~/.claude/hooks/pdlc/hooks/protected_bash_guard.py"
CONVERSATION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"  # a made-up session id
AGENT_VIEW_OFF = "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1"  # in front of every command that starts a role
RULE = "Ask Sam before you change the ACME logo."
WAITING = "Sam: pick the launch date"
NAME = "zorblax"  # stands in for a name that must not be published
NAMES_KEY = bytes(range(32)).hex()  # a throwaway key, never the real one
# Every Rex session the checks use, and what runs in it. The private server takes no more than these.
SESSIONS = {"acme-build-task-1": "/bin/cat", "acme-spare": "/bin/cat", "acme-shell": "/bin/sh"}

Result = namedtuple("Result", "shown code out err")
Step = namedtuple("Step", "part programs after check")


class Wrong(Exception):
    """A result that is not what it should be."""

    def __init__(self, expected, got, shown=None):
        self.expected, self.got, self.shown = expected, got, shown


class NotRun(Exception):
    """A step that could not run. The message says why."""


class Sandbox:
    """The temp folder, the environment every command gets, and the private Rex server."""

    def __init__(self, verbose):
        self.verbose = verbose
        self.server = None
        self.running = {}  # each command that has not ended: what to show for it
        self.entry = None  # the guard entry wf-init prints
        self.last = None  # the last command run
        self.root = make_folder()
        self.home = self.root / "home"
        self.project = self.home / "code/acme-app"
        self.profile = self.home / "profiles/acme"
        self.registry = self.home / ".config/pdlc/profiles.toml"
        self.settings = self.home / ".claude/settings.json"
        self.stage = self.root / "stage"
        self.socket = self.root / "rex.sock"
        for folder in (self.project, self.home / ".claude", self.root / "tmp", self.root / "programs"):
            folder.mkdir(parents=True)
        write(self.home / ".gitconfig", "[user]\n\tname = Sam\n\temail = sam@example.com\n")
        self.missing = {name for name in PROGRAMS if not self.link(name, shutil.which(name))}
        self.link("python3", sys.executable)
        # Built from nothing: the caller's variables lead to the real profiles, settings and Rex
        # server, and its PATH has the main checkout's wf- commands.
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{REPO / 'bin'}:{self.root / 'programs'}:/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(self.root / "tmp"),
            "LANG": "en_US.UTF-8",
            "PDLC_HOME": str(self.home / ".claude"),
            "PDLC_REGISTRY": str(self.registry),
            "REX_SERVER": f"unix://{self.socket}",
            "REX_AUTOSTART": "false",  # never start or reach the real one
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",  # no __pycache__ in the checkout
        }

    def link(self, name, program):
        """Put one program on the PATH, without the rest of its folder."""
        if program:
            (self.root / "programs" / name).symlink_to(os.path.abspath(program))
        return bool(program)

    def run(self, *command, code=0, has=(), lacks=(), prints=None, stdin="", cwd=None, within=0, **env):
        """Run a command and return its Result. Raises Wrong unless it exits with code and prints what it should.

        has and lacks are texts to find, or not, in stdout and stderr; prints is all of both.
        within is how many seconds to keep trying, for a screen that needs a moment.
        """
        command = [str(word) for word in command]
        end = time.monotonic() + within
        while True:
            result = self.finish(self.start(*command, cwd=cwd, **env), stdin)
            said = result.out + result.err
            expected = [f"exit {code}"] if result.code != code else []
            expected += [f"the text {json.dumps(text)}" for text in has if text not in said]
            expected += [f"no text {json.dumps(text)}" for text in lacks if text in said]
            if prints is not None and said != prints:
                expected.append(f"exactly this output:\n{indented(prints)}")
            if not expected:
                return result
            if time.monotonic() >= end:
                raise Wrong(", and ".join(expected), told(result), result.shown)
            time.sleep(0.1)

    def start(self, *command, cwd=None, **env):
        """Start a command, for finish()."""
        shown = " ".join([*(f"{name}={shlex.quote(value)}" for name, value in env.items()), shlex.join(command)])
        self.last = shown
        try:
            # In a session of its own, so that what it starts can be stopped with it.
            with uninterrupted():
                process = subprocess.Popen(
                    command, cwd=cwd or self.home, env={**self.env, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", start_new_session=True,
                )
                self.running[process] = shown
        except OSError as error:
            raise Wrong("a command that starts", str(error), shown) from None
        return process

    def finish(self, process, stdin=""):
        """Give a started command its input, wait for its end and return its Result."""
        shown = self.running[process] + (f"\n  input:    {stdin}" if stdin else "")
        self.last = shown
        try:
            out, err = process.communicate(stdin, timeout=COMMAND_LIMIT)
        except subprocess.TimeoutExpired:
            self.stop(process)
            raise Wrong(f"an answer within {COMMAND_LIMIT} seconds", "none", shown) from None
        del self.running[process]
        result = Result(shown, process.returncode, out, err)
        if self.verbose:
            print(f"\n$ {shown}\n{told(result)}", flush=True)
        return result

    def stop(self, process):
        """Stop a command that has not ended, and what it started."""
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):  # it has just ended; macOS then says PermissionError
            pass
        process.communicate()
        del self.running[process]

    def fill_in_profile(self):
        """Fill in what wf-init leaves for the owner, once."""
        workflow, rules = self.profile / "workflow.toml", self.profile / "workflow-rules.md"
        text = workflow.read_text(encoding="utf-8")
        if '"<owner>"' not in text:
            return
        for blank, value in {"<owner>": "Sam", "<kit>": "main", "<prefix>": "acme"}.items():
            text = text.replace(f'"{blank}"', f'"{value}"')
        text += '\n[[protected]]\nneedle = "acme-sealed"\nvariable = "ACME_SEALED_DIR"\nmessage = "Run `acme validate` instead."\n'
        write(workflow, text)
        write(rules, rules.read_text(encoding="utf-8").replace("- <rule>", f"- {RULE}"))

    def write_run_and_clean(self):
        """Two small commands for a folder that is kept: one to work in it, and one to remove it."""
        settings = shlex.join(f"{name}={value}" for name, value in self.env.items())
        write(self.root / "run", f'#!/bin/sh\ncd {shlex.quote(str(self.project))} && exec env -i {settings} "$@"\n', 0o755)
        stop = ""
        if self.server:
            pid = self.server.pid
            # The number could be another program's by then, so it looks for the socket first.
            stop = (f'case "$(ps -ww -o command= -p {pid})" in *{shlex.quote(str(self.socket))}*)\n'
                    f"  kill {pid}; while kill -0 {pid} 2>/dev/null; do sleep 0.1; done;;\nesac\n")
        write(self.root / "clean", f"#!/bin/sh\n{stop}exec rm -rf {shlex.quote(str(self.root))}\n", 0o755)

    def close(self):
        for process in list(self.running):
            self.stop(process)
        if self.server:
            self.server.terminate()
            try:
                self.server.wait(WAIT_LIMIT)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
        end = time.monotonic() + WAIT_LIMIT
        while self.root.exists():  # again if a program that is just ending writes one more file
            shutil.rmtree(self.root, ignore_errors=time.monotonic() < end)


def interrupt(*_):
    raise KeyboardInterrupt


@contextlib.contextmanager
def uninterrupted():
    """Put off Ctrl-C until a new folder or program is noted, or the cleanup would not know of it."""
    came = []
    for number in SIGNALS:
        signal.signal(number, lambda *_: came.append(True))
    try:
        yield
    finally:
        for number in SIGNALS:
            signal.signal(number, interrupt)
    if came:
        raise KeyboardInterrupt


def make_folder():
    """A new temp folder whose path is short enough for a socket in it."""
    for parent in (None, "/tmp"):
        folder = Path(tempfile.mkdtemp(prefix="pdlc-", dir=parent)).resolve()
        if len(os.fsencode(folder / "rex.sock")) <= SOCKET_PATH_LIMIT:
            return folder
        folder.rmdir()
    raise SystemExit("verify: /tmp leads to a path that is too long for a socket")


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def indented(text):
    return "".join(f"    {line}\n" for line in text.splitlines()).rstrip("\n") or "    (nothing)"


def told(result):
    parts = [f"exit {result.code}"]
    parts += [f"  {name}:\n{indented(text)}" for name, text in (("stdout", result.out), ("stderr", result.err)) if text]
    return "\n".join(parts if len(parts) > 1 else [*parts, "  no output"])


def same(what, got, expected):
    if got != expected:
        raise Wrong(f"{what}:\n{indented(str(expected))}", f"\n{indented(str(got))}")


# The scripts that set a project up


def check_wf_init(box):
    guard = box.home / ".claude/hooks/pdlc"
    installed = box.run("wf-init", "--install-guard", has=[
        f"installed {guard}/hooks/protected_bash_guard.py", f"installed {guard}/lib/pdlc_profile.py",
        "no project is set up yet", 'Add this entry to the "PreToolUse" list under "hooks" in',
    ])
    box.entry = json.loads(installed.out[installed.out.index("\n{"):])
    same("the guard entry's onFailure", box.entry["hooks"][0]["onFailure"], "block")
    same("the guard's path in the entry", box.entry["hooks"][0]["command"].endswith(f" {GUARD_WORD}"), True)
    for name in ("hooks/protected_bash_guard.py", "lib/pdlc_profile.py"):
        same(f"a copy of {name} at {guard}", (guard / name).read_text(encoding="utf-8"), (REPO / name).read_text(encoding="utf-8"))

    box.run("git", "init", "-q", box.project)
    setup = ("wf-init", "--profile", box.profile, "--root", box.project)
    files = [box.profile / name for name in ("workflow.toml", "workflow-rules.md", "decisions.md")]
    files += [box.project / ".claude/advisor" / name for name in ("handoff.md", "carry-forward.md", "rulings.md")]
    box.run(*setup, has=[*(f"created {file}\n" for file in files), "excluded /.claude/advisor in ",
                         f"registered {box.profile} in {box.registry}\n"])
    box.run("git", "-C", box.project, "status", "--porcelain", prints="")  # the state folder stays out of git
    box.run(*setup, has=[*(f"kept {file} (already there)\n" for file in files), f"already registered {box.profile}"])

    registered = box.registry.read_text(encoding="utf-8")
    box.run("wf-init", "--profile", box.home / "profiles/beta", "--root", box.home / "nowhere", code=1, has=["nowhere is not a folder"])
    box.run("wf-init", "--profile", box.home / "profiles/beta", "--root", box.home / "profiles", has=["not a git repo", "registered "])
    box.run("wf-init", "--remove", box.home / "profiles/beta", has=[f"removed {box.home}/profiles/beta from {box.registry}"])
    same("the registry as it was before the second project", box.registry.read_text(encoding="utf-8"), registered)


def check_wf_check(box):
    write(box.home / ".claude/kits/kits.conf", "main  ~/.claude\n")
    workflow = box.profile / "workflow.toml"
    box.run("wf-check", code=1, lacks=["all checks passed"], has=[
        f'FAIL     {workflow}: owner is still the template placeholder "<owner>"; fill it in\n',
        "workflow-rules.md still holds the template placeholder line", f"FAIL     cannot read {box.settings}",
    ])
    box.fill_in_profile()
    write(box.settings, "{}\n")
    box.run("wf-check", code=1, has=[f"FAIL     {box.settings}: no PreToolUse guard entry for Bash", "wf-check: 1 problem\n"])
    write(box.settings, json.dumps({"hooks": {"PreToolUse": [box.entry]}}))
    canaries = ["blocked      ls acme-sealed\n", "blocked      echo $ACME_SEALED_DIR\n"]
    box.run("wf-check", lacks=["FAIL", "ERROR", "NOT BLOCKED"], has=[
        "1 profiles, 1 protected entries\n", f"ok       {workflow}: no template placeholders\n", *canaries, "wf-check: all checks passed\n",
    ])
    # The real guard lets the calls through when its registry is empty, and wf-check must see that.
    empty, open_settings = box.root / "empty.toml", box.root / "open.json"
    write(empty, "")
    write(open_settings, json.dumps({"env": {"PDLC_REGISTRY": str(empty)}, "hooks": {"PreToolUse": [box.entry]}}))
    box.run("wf-check", "--settings", open_settings, code=1, lacks=["all checks passed"], has=["NOT BLOCKED  ls acme-sealed (exit 0)\n"])
    box.run("wf-check", code=1, **path_needle(box))
    # With nothing protected there is no canary, so a harmless call must show that an entry is dead.
    plain, dead_settings = nothing_protected(box), box.root / "dead.json"
    gone = f"{shlex.quote(str(box.root / 'gone/python3'))} {GUARD_WORD}"
    write(dead_settings, json.dumps({"hooks": {"PreToolUse": [{**box.entry, "hooks": [{**box.entry["hooks"][0], "command": gone}]}]}}))
    box.run("wf-check", "--settings", dead_settings, code=1, lacks=["all checks passed"], **plain, has=[
        f"FAIL     {dead_settings}: {gone}: does not let a harmless call through (exit 127: ", "wf-check: 1 problem\n",
    ])
    bash_only = box.root / "bash-only.json"
    write(bash_only, json.dumps({"hooks": {"PreToolUse": [{**box.entry, "matcher": "Bash"}]}}))
    left_out = f"{bash_only}: no PreToolUse guard entry for Monitor ("
    box.run("wf-check", "--settings", bash_only, code=1, lacks=["all checks passed"], has=[f"FAIL     {left_out}", "wf-check: 1 problem\n"])
    box.run("wf-check", "--settings", box.settings, lacks=["FAIL"], has=["no protected entries, ", "wf-check: all checks passed\n"], **plain)
    check_shared_entry(box, canaries)


def check_shared_entry(box, canaries):
    """One guard entry, with its Python in the home folder, under two home folders."""
    homes = box.home, box.root / "second home"
    for home in homes:
        (home / "py").mkdir(parents=True)
        (home / "py/python3").symlink_to(os.path.abspath(sys.executable))
    install = ("wf-init", "--install-guard", "--python")
    printed = box.run(*install, homes[0] / "py/python3", has=[f"{box.settings}: its guard entry does not call ~/py/python3\n"])
    entry = json.loads(printed.out[printed.out.index("\n{"):])
    same("the command in the entry", entry["hooks"][0]["command"], f"~/py/python3 {GUARD_WORD}")
    second = {"HOME": str(homes[1]), "PDLC_HOME": str(homes[1] / ".claude")}
    box.run(*install, homes[1] / "py/python3", **second)
    shared = homes[1] / ".claude/settings.json"
    write(shared, json.dumps({"hooks": {"PreToolUse": [entry]}}))
    box.run("wf-check", "--settings", shared, lacks=["FAIL", "ERROR", "NOT BLOCKED"], has=[
        f"{shared}: ~/py/python3 {GUARD_WORD}\n", *canaries, "wf-check: all checks passed\n",
    ], **second)
    # The same entry with the first home folder spelled out works there, blocks under the second one, and is noted.
    spelled_out = shlex.join([str(homes[0] / "py/python3"), str(homes[0] / GUARD_WORD.removeprefix("~/"))])
    first_settings = box.settings.read_text(encoding="utf-8")
    write(box.settings, json.dumps({"hooks": {"PreToolUse": [{**entry, "hooks": [{**entry["hooks"][0], "command": spelled_out}]}]}}))
    box.run("wf-init", "--install-guard", lacks=["Fix the guard entry", "Add this entry"], has=[
        f"{box.settings}: has the guard entry\n", f"The guard entry holds the path of this computer's home folder in {box.settings}.\n",
        f"on a computer whose home folder is not {box.home}.\n", f" {GUARD_WORD}\"",
    ])
    # In a file whose env sets another home folder, ~/ would lead there, so it gets full paths.
    write(box.settings, json.dumps({"env": {"HOME": str(homes[1])}}))
    box.run(*install, homes[0] / "py/python3", has=["The next entry has full paths.", f'"command": "{spelled_out}"'])
    write(box.settings, first_settings)


def path_needle(box):
    """A registry with one profile whose needle is a path, and what every script must say, and not say, about it."""
    folder = box.root / "path-needle"
    write(folder / "profile/workflow.toml", '[[protected]]\nneedle = "~/code/acme-vault"\n')
    write(folder / "profiles.toml", f'[[profile]]\npath = "{folder}/profile"\nroots = ["{folder}"]\n')
    said = f"{folder}/profile/workflow.toml: protected entry 1: needle must be the folder's name, not its path"
    return {"has": [said], "lacks": ["acme-vault", "all checks passed"], "PDLC_REGISTRY": str(folder / "profiles.toml")}


def nothing_protected(box):
    """The environment for a registry with one profile, filled in, that protects no folder."""
    folder = box.root / "nothing-protected"
    write(folder / "profile/workflow.toml", 'owner = "Sam"\nkit = "main"\n')
    write(folder / "profile/workflow-rules.md", f"- {RULE}\n")
    write(folder / "profiles.toml", f'[[profile]]\npath = "{folder}/profile"\nroots = ["{folder}"]\n')
    return {"PDLC_REGISTRY": str(folder / "profiles.toml")}


# The hooks


def hooks_for(event, trigger):
    """The hooks hooks.json has Claude Code run for this event and tool or source."""
    groups = json.loads((REPO / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"].get(event, [])
    return [hook for group in groups if re.fullmatch(group["matcher"], trigger) for hook in group["hooks"]]


def check_hooks_json(box):
    guards = {"protected_bash_guard.py": "block", "inbox_guard.py": "block"}
    wanted = [("PreToolUse", tool, guards) for tool in ("Bash", "Monitor")]
    wanted += [("SessionStart", source, {"print_rules.py": None}) for source in ("startup", "resume", "clear", "compact", "fork")]
    for event, trigger, scripts in wanted:
        got = {hook["command"].rstrip('"').split("/")[-1]: hook.get("onFailure") for hook in hooks_for(event, trigger)}
        same(f"the hooks for {event} {trigger}, with their onFailure", got, scripts)


def run_hook(box, script, event, trigger, call, **expected):
    """Run one plugin hook by its command in hooks.json, the way Claude Code does, with its input on stdin."""
    commands = [hook["command"] for hook in hooks_for(event, trigger) if script in hook["command"]]
    if len(commands) != 1:
        raise Wrong(f"one entry in hooks.json that runs {script} for {event} {trigger}", str(len(commands)))
    call = json.dumps({"hook_event_name": event, "cwd": str(box.project), **call})
    return box.run("sh", "-c", commands[0], stdin=call, CLAUDE_PLUGIN_ROOT=str(REPO), **expected)


def tool_call(box, script, tool, command, agent=None, **expected):
    call = {"tool_name": tool, "tool_input": {"command": command}} | ({"agent_type": agent} if agent else {})
    return run_hook(box, script, "PreToolUse", tool, call, **expected)


def broken_registry(box):
    path = box.root / "broken.toml"
    write(path, "[[profile]\n")
    return {"PDLC_REGISTRY": str(path)}


def log_conversation(box, data, title):
    """Have the hook log the start of a coordinator with this name, and return the call it got."""
    call = {
        "source": "startup", "agent_type": "pdlc:coordinator", "session_id": CONVERSATION, "session_title": title,
        "transcript_path": str(box.root / "conversation.jsonl"),
    }
    run_hook(box, "print_rules.py", "SessionStart", "startup", call, CLAUDE_PLUGIN_DATA=str(data))
    return call


def check_print_rules(box):
    box.fill_in_profile()
    rules = box.profile / "workflow-rules.md"

    def start(cwd, **expected):
        run_hook(box, "print_rules.py", "SessionStart", "startup", {"source": "startup", "cwd": str(cwd)}, **expected)

    start(box.project, has=[RULE], prints=f"pdlc: project rules from {rules}\n\n{rules.read_text(encoding='utf-8')}")
    start(box.home, prints="")
    start(box.project, has=["pdlc: cannot parse "], lacks=[RULE, "Traceback"], **broken_registry(box))
    data = box.root / "plugin-data"
    call = log_conversation(box, data, "acme-coordinator")
    logged = json.loads((data / "session-start.log").read_text(encoding="utf-8"))
    same("the hook's log line", {key: logged.get(key) for key in [*call, "cwd"]}, {**call, "cwd": str(box.project)})


def check_protected_guard(box):
    box.fill_in_profile()
    guard = "protected_bash_guard.py"
    refused = ["Refused: this command names a protected folder", "Run `acme validate` instead."]
    tool_call(box, guard, "Bash", "ls ~/code/acme-sealed", code=2, has=refused)
    tool_call(box, guard, "Monitor", 'cat "$ACME_SEALED_DIR/a"', code=2, has=refused)
    tool_call(box, guard, "Bash", "git status", prints="")
    tool_call(box, guard, "Bash", "git status", code=2, has=["Every Bash call is blocked until this is fixed"], **broken_registry(box))
    tool_call(box, guard, "Bash", "git status", code=2, **path_needle(box))


def check_inbox_guard(box):
    guard, inbox = "inbox_guard.py", "pdlc:inbox"
    allowed = tool_call(box, guard, "Bash", "wf-inbox acme", inbox)
    same("a decision that lets wf-inbox run", json.loads(allowed.out or "{}").get("hookSpecificOutput", {}).get("permissionDecision"), "allow")
    for tool, command in (("Bash", "wf-inbox; rex send x"), ("Bash", "ls"), ("Monitor", "wf-inbox")):
        tool_call(box, guard, tool, command, inbox, code=2, has=["Refused: the inbox agent is read-only."])
    tool_call(box, guard, "Bash", "ls", "pdlc:builder", prints="")
    tool_call(box, guard, "Bash", "ls", prints="")


def check_wf_stage(box):
    source, manifest = box.home / "code/acme-report", box.home / "profiles/stage"
    write(source / "SPEC.md", "# Spec\n\n## Goal\n\nThe goal.\n\n## The report\n\nOne page.\n\n## Later\n\nMore.\n")
    write(source / "records/r-1/inputs/log.txt", "input\n")
    write(source / "records/r-1/answer.md", "ANSWER\n")
    write(manifest / "count", '#!/bin/sh\nls "$1" | wc -l | tr -d " "\n', 0o755)
    write(manifest / "author.md", "---\nname: author\ndescription: Writes the report.\n---\n\nWrite it.\n")
    write(manifest / "manifest.toml", f"""\
source = "{source}"
agent = "author.md"
writable = ["out/report.md"]

[[copy]]
from = "records"
include = "r-*/inputs"
to = "examples"

[[section]]
from = "SPEC.md"
heading = "The report"
to = "spec-section.md"

[[generate]]
script = "count"
args = ["records"]
to = "count.txt"
""")
    command = ("wf-stage", "--manifest", manifest / "manifest.toml", "--out", box.stage)
    box.run(*command, prints=f"staged {box.stage}\nnext: start a session in {box.stage} with --agent author\n")
    files = {str(path.relative_to(box.stage)) for path in box.stage.rglob("*") if path.is_file()}
    same("the staged files", sorted(files), [
        ".claude/agents/author.md", ".claude/hooks/clean_room_guard.py", ".claude/settings.json",
        "count.txt", "examples/r-1/inputs/log.txt", "spec-section.md",
    ])
    same("the section", (box.stage / "spec-section.md").read_text(encoding="utf-8"), "## The report\n\nOne page.\n")
    same("what the script printed", (box.stage / "count.txt").read_text(encoding="utf-8"), "1\n")
    guard = staged_guard(box)
    same("a guard for every tool, that blocks when it cannot start", (guard["matcher"], guard["hooks"][0]["onFailure"]), ("*", "block"))
    box.run(*command, code=1, has=[f"wf-stage: {box.stage} already exists"])


def staged_guard(box):
    """The guard entry that wf-stage wrote into the staged folder's settings."""
    return json.loads((box.stage / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]


def check_clean_room_guard(box):
    command = staged_guard(box)["hooks"][0]["command"]

    def call(tool, tool_input, **expected):
        sent = {"hook_event_name": "PreToolUse", "cwd": str(box.stage), "tool_name": tool, "tool_input": tool_input}
        box.run("sh", "-c", command, stdin=json.dumps(sent), cwd=box.stage, **expected)

    call("Read", {"file_path": str(box.stage / "spec-section.md")}, prints="")
    call("Read", {"file_path": str(box.home / "code/acme-report/records/r-1/answer.md")}, code=2, has=["outside the staging folder is not allowed"])
    call("Write", {"file_path": "out/report.md", "content": "x"}, prints="")
    call("Write", {"file_path": "count.txt", "content": "x"}, code=2, has=["Write may only change out/report.md"])
    call("Bash", {"command": "ls"}, code=2, has=["Bash is not available in the clean-room session"])


def check_wf_names(box):
    # A copy, since the list beside the script must be made with the throwaway key.
    copy, work = box.root / "names", box.home / "names"
    shutil.copytree(REPO / "lib", copy / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "bin").mkdir()
    shutil.copy2(REPO / "bin/wf-names", copy / "bin/wf-names")
    make = "import sys; from pdlc_names import *; key = bytes.fromhex(sys.argv[1]); print('check', digest(CHECK_TEXT, key), *hashes_for([sys.argv[2]], key))"
    made = box.run("python3", "-c", make, NAMES_KEY, NAME, cwd=copy / "lib", PYTHONPATH=str(copy / "lib"))
    check, digest, *hashes = made.out.split()
    write(copy / "lib/forbidden-words.hmac", "\n".join([f"{check} {digest}", *hashes]) + "\n")
    write(work / "clean.md", "Nothing here.\n")
    write(work / "named.md", f"Fine.\nMade for {NAME.title()}.\n")
    key = {"PDLC_FORBIDDEN_WORDS_KEY": NAMES_KEY}
    box.run(copy / "bin/wf-names", "clean.md", cwd=work, prints="wf-names: 1 file checked, no names found\n", **key)
    box.run(copy / "bin/wf-names", "clean.md", "named.md", cwd=work, code=1,
            prints="named.md:2\nwf-names: 2 files checked, names found in 1\n", **key)
    # The checkout's own script and list, which need the real key.
    box.run("wf-names", "clean.md", cwd=work, code=2, has=["wf-names: cannot check: no key: set PDLC_FORBIDDEN_WORDS_KEY"])
    box.run("wf-names", "clean.md", cwd=work, code=2, has=["is not the key forbidden-words.hmac was made with"], **key)


# The scripts that talk to Rex and beads


def start_task_list(box):
    """Start making a task list. That takes beads 5 seconds, so the other parts run meanwhile."""
    tasks = box.home / "tasks"
    tasks.mkdir()
    box.run("beads", "metrics", "off", has=["now OFF"])  # in the temp home, before its first real command
    box.run("git", "init", "-q", tasks)
    box.task_list = box.start("beads", "init", "--quiet", "--non-interactive", "--skip-agents", "--skip-hooks", "--prefix", "demo", cwd=tasks)


def start_rex(box):
    log = box.root / "rex.log"
    write(box.root / "init.lua", "")
    command = ["rex", "server", "run", "--listen", box.env["REX_SERVER"], "--state-dir", str(box.root / "rex-state"),
               "--config", str(box.root / "init.lua"), "--restore=false",
               "--max-sessions", str(len(SESSIONS)), "--max-blocks", str(len(SESSIONS))]
    with open(log, "w") as output, uninterrupted():
        # In a session of its own, so Ctrl-C leaves it to close().
        box.server = subprocess.Popen(command, cwd=box.home, env=box.env, stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=subprocess.STDOUT, start_new_session=True)
    end = time.monotonic() + WAIT_LIMIT
    while not answers(box.socket):
        if box.server.poll() is not None or time.monotonic() > end:
            raise NotRun(f"the private Rex server did not start. Its log ends with:\n{indented(log.read_text(errors='replace')[-1000:])}")
        time.sleep(0.02)
    # Before anything else talks to Rex: this must be the server started above.
    same("the private server's process id", json.loads(box.run("rex", "whoami", "--json").out)["pid"], box.server.pid)
    # The server is full before wf-start runs. So one that ignores --dry-run gets no session, and
    # has no shell to type the command into that starts the real Claude.
    for label, program in SESSIONS.items():
        box.run(*new_session(box, label, program))
    box.run(*new_session(box, "acme-too-many", "/bin/cat"), code=1, has=[f"maximum of {len(SESSIONS)} sessions"])


def answers(path):
    with socket.socket(socket.AF_UNIX) as client:
        try:
            client.connect(str(path))
        except OSError:
            return False
    return True


def new_session(box, label, program):
    # --shell=none: a shell that Rex starts goes through login, which brings the real home folder back.
    return ("rex", "new", label, "-c", box.project, "--shell=none", "--", program)


def check_wf_start(box):
    box.fill_in_profile()
    write(box.home / ".claude/kits/kits.conf", "main  ~/.claude\nother  ~/.claude-other\n")
    write(box.registry.with_name("inbox.toml"), f'kit = "main"\ntasks = "{box.home}/tasks"\n')
    run = f"Runs:   {AGENT_VIEW_OFF} claude-kit main --agent pdlc:"
    where = "Where:  a new Rex session, acme-{}\nFolder: " + f"{box.project}\n{run}"
    box.run("wf-start", "acme", "--dry-run",
            prints=where.format("coordinator") + "coordinator --effort high -n acme-coordinator 'Run your restart procedure.'\n")
    box.run("wf-start", "--expert", "color contrast", "--dry-run", cwd=box.project,
            has=["Project: acme\nSubject: color contrast\n" + where.format("expert")
                 + "expert --effort high -n acme-expert 'Subject: color contrast. List the decisions"])
    box.run("wf-start", "--inbox", "--dry-run", has=[f"Folder: {box.registry.parent}\n{run}inbox --effort high -n inbox 'What needs me?'\n"])
    box.run("wf-start", "nosuch", "--dry-run", code=1,
            has=["wf-start: no project or folder called nosuch. Projects that are set up: acme, acme-app. To set up a new one, "])
    box.run("wf-start", "acme", "--kit", "nosuch", "--dry-run", code=1, has=["there is no kit called nosuch. Yours are: main, other."])
    box.run("wf-start", "--inbox", "--resume", "--dry-run", code=1, has=["--inbox takes no --resume"])
    none = "no saved conversation was found for the {} of acme under the kit main"
    pick = f"cd {box.project} && {AGENT_VIEW_OFF} claude-kit main --resume --agent pdlc:"
    box.run("wf-start", "acme", "--resume", "--dry-run", code=1, has=[none.format("coordinator"), "\n  wf-start acme\n", f"{pick}coordinator "])
    data = box.home / ".claude/plugins/data/pdlc-pdlc-local"
    log_conversation(box, data, "acme-coordinator")
    box.run("wf-start", "acme", "--resume", "--dry-run", code=1, has=[none.format("coordinator")])  # it has no transcript yet
    write(box.root / "conversation.jsonl", "{}\n")
    # This also asks the real claude which sessions run in the temp home folder. Once from a shell that
    # has the variable, as a role's own shell commands do: claude refuses to answer there.
    box.run("claude", "agents", "--json", code=1, has=["CLAUDE_CODE_DISABLE_AGENT_VIEW"], CLAUDE_CODE_DISABLE_AGENT_VIEW="1")
    for shell in ({}, {"CLAUDE_CODE_DISABLE_AGENT_VIEW": "1"}):
        box.run("wf-start", "acme", "--resume", "--dry-run", **shell, has=[
            f"Takes:  the conversation of acme-coordinator logged in {box.project} on ",
            f"Runs:   {AGENT_VIEW_OFF} claude-kit main --resume {CONVERSATION} --agent pdlc:coordinator --effort high --system-prompt-snapshot off "
            "-n acme-coordinator 'Run your restart procedure.'\n",
        ])
    # Under a kit that has none, it names the one main has. The real claude-kit must know the command it gives.
    box.run("wf-start", "acme", "--resume", "--kit", "other", "--dry-run", code=1, has=[
        "of acme under the kit other", "The kit main has the conversation of acme-coordinator", "\n  wf-start acme --resume --kit main\n",
        f"\n  {AGENT_VIEW_OFF} claude-kit move other {CONVERSATION} --agent pdlc:coordinator ",
    ])
    box.run("claude-kit", "move", code=2, has=["usage: claude-kit move"])
    box.run("wf-start", "acme", "--expert", "--resume", "--dry-run", code=1, has=[none.format("expert"), '\n  wf-start acme --expert "SUBJECT"\n'])
    settings = box.settings.read_text(encoding="utf-8") if box.settings.exists() else None
    write(box.settings, json.dumps({**json.loads("{}" if settings is None else settings), "disableAgentView": True}))
    box.run("wf-start", "acme", "--resume", "--dry-run", code=1,
            has=["cannot tell whether the conversation of acme-coordinator", "`claude agents --json` failed", "disableAgentView"])
    if settings is None:
        box.settings.unlink()
    else:
        write(box.settings, settings)
    box.run("rex", "session", "rename", "acme-spare", "acme-coordinator")
    box.run("wf-start", "acme", "--dry-run",
            prints="acme-coordinator is already open. If Claude has quit there, run `wf-start acme --here` in it.\n")
    box.run("wf-start", "acme", "--resume", "--dry-run",
            prints="acme-coordinator is already open. If Claude has quit there, run `wf-start acme --resume --here` in it.\n")


def check_wf_session(box):
    label, text, done = "acme-build-task-1", "Hello from the verify skill", box.root / "task.done"
    box.run("wf-session", "send", label, text, prints="")
    # Twice: as it was typed, and by cat once Enter was pressed.
    box.run("wf-session", "state", label, prints=f"idle\n{text}\n{text}\n", within=WAIT_LIMIT)
    box.run("wf-session", "tail", label, "1", prints=f"{text}\n")
    box.run("wf-session", "busy", label, code=1, prints="")
    box.run("wf-session", "wait-for", label, done, "0", code=2, has=[f"wf-session: no file {done} after 0s"])
    write(done, "done\n")
    box.run("wf-session", "wait-for", label, done, "30", prints=f"done\n{text}\n{text}\n")
    box.run("wf-session", "state", "nosuch", code=1, has=["wf-session: no Rex session labelled nosuch"])
    box.run("wf-session", "send", "acme-shell", text, code=1, has=["a shell is in front in acme-shell", "nothing was typed"])
    box.run("wf-session", "tail", "acme-shell", lacks=[text])
    # The command that starts a role goes in. There is no claude at this path, so the shell finds none to start.
    role = f"{AGENT_VIEW_OFF} none/claude --agent pdlc:builder"
    box.run("wf-session", "send", "acme-shell", role.replace("env ", "env PATH=/tmp "), code=1, has=["nothing was typed"])
    box.run("wf-session", "tail", "acme-shell", lacks=["none/claude"])
    box.run("wf-session", "send", "acme-shell", role, prints="")
    box.run("wf-session", "tail", "acme-shell", has=["env: none/claude: No such file or directory"], within=WAIT_LIMIT)


def check_wf_inbox(box):
    box.fill_in_profile()
    tasks = box.home / "tasks"
    write(box.registry.with_name("inbox.toml"), f'kit = "main"\ntasks = "{tasks}"\n')
    handoff, section = box.project / ".claude/advisor/handoff.md", "## Waiting on the owner\n"
    write(handoff, handoff.read_text(encoding="utf-8").replace(section, f"{section}\n- {WAITING}\n"))
    made = box.finish(box.task_list)
    if made.code:
        raise Wrong("exit 0", told(made), made.shown)
    issue = box.run("beads", "create", "Approve the ACME colors", "-l", "acme,human", "--silent", cwd=tasks).out.strip()
    box.run("beads", "create", "Rename a button", "-l", "acme", "--silent", cwd=tasks)
    waiting = [
        "# Sessions where Claude is running: 0\n", "project: acme\nno open session\nhandoff last changed: ", f"  | - {WAITING}\n",
        f"issue: {issue}  P2  open  ", "  labels: acme, human  no open session\n  | Approve the ACME colors\n",
        # The owner has not listed the variable, so the inbox cannot know where that folder is.
        "ACME_SEALED_DIR, a protected variable in ", "so no screen is read",
    ]
    box.run("wf-inbox", has=[*waiting, "# Issues that need the owner: 1,"], lacks=["Rename a button"])
    box.run("wf-inbox", "acme", has=[*waiting, "# Issues of acme that are not closed: 2,", "  | Rename a button\n"])
    box.run("wf-inbox", "acme; ls", code=2, has=["PROJECT must be a plain name"])
    # In a folder of its own, so a kept folder has settings that work.
    broken = box.root / "broken-inbox/profiles.toml"
    write(broken, box.registry.read_text(encoding="utf-8"))
    write(broken.with_name("inbox.toml"), 'kit = "main"\n')
    box.run("wf-inbox", has=["inbox.toml: `tasks` is missing", "no issue is listed", "# Issues: not known\n"], PDLC_REGISTRY=str(broken))


def check_wf_pull(box):
    # .invalid never resolves (RFC 2606), so this reaches no machine.
    box.run("wf-pull", "acme", "--from", "acme.invalid", code=1, has=["wf-pull: a command on acme.invalid failed: ssh: "])
    box.run("wf-pull", "acme", "--from=-oProxyCommand=ls", code=1, has=["is not the name of a machine"])


# What each part needs: programs on PATH, and other parts that must have passed.
STEPS = [
    Step("task list", ["git", "beads"], [], start_task_list),
    Step("wf-init", ["git"], [], check_wf_init),
    Step("wf-check", ["claude-kit"], ["wf-init"], check_wf_check),
    Step("hooks.json", [], [], check_hooks_json),
    Step("print_rules.py", [], ["wf-init"], check_print_rules),
    Step("protected_bash_guard.py", [], ["wf-init"], check_protected_guard),
    Step("inbox_guard.py", [], [], check_inbox_guard),
    Step("wf-stage", [], [], check_wf_stage),
    Step("clean_room_guard.py", [], ["wf-stage"], check_clean_room_guard),
    Step("wf-names", [], [], check_wf_names),
    Step("wf-pull", ["git"], [], check_wf_pull),
    Step("Rex server", ["rex"], [], start_rex),
    Step("wf-start", ["claude-kit", "claude", "rex"], ["wf-init", "Rex server"], check_wf_start),
    Step("wf-session", ["rex"], ["Rex server"], check_wf_session),
    Step("wf-inbox", ["git", "beads", "rex"], ["wf-init", "Rex server", "task list"], check_wf_inbox),
]


def run_step(box, step, passed):
    """Run one step and say how it went: "ok", "FAILED" or "NOT RUN"."""
    absent = [name for name in step.programs if name in box.missing]
    unmet = [part for part in step.after if part not in passed]
    try:
        if absent:
            raise NotRun(f"{' and '.join(absent)} {'are' if len(absent) > 1 else 'is'} not on PATH")
        if unmet:
            raise NotRun(f"{' and '.join(unmet)} did not pass, and this builds on it")
        box.last = None
        step.check(box)
    except NotRun as reason:
        print(f"NOT RUN  {step.part}: {reason}", flush=True)
        return "NOT RUN"
    except Exception as error:
        if not isinstance(error, Wrong):  # such as a file that a script should have made
            error = Wrong("a result this check can read", f"{type(error).__name__}: {error}")
        shown = error.shown or f"{box.last} (the last one before the check)"
        print(f"FAILED   {step.part}\n  command:  {shown}\n  expected: {error.expected}\n  got:      {error.got}", flush=True)
        return "FAILED"
    print(f"ok       {step.part}", flush=True)
    return "ok"


def checkout(box):
    """This checkout's commit, and whether it has changes that are not in it."""

    def git(*args):
        command = ["git", "-C", str(REPO), *args]
        done = subprocess.run(command, capture_output=True, text=True, env={**box.env, "GIT_OPTIONAL_LOCKS": "0"})
        return done.stdout.strip() if done.returncode == 0 else ""

    if "git" in box.missing or git("rev-parse", "--show-toplevel") != str(REPO):
        return "not known: this is no git checkout, or git is not on PATH"
    return f"{git('rev-parse', 'HEAD')}, {'with' if git('status', '--porcelain') else 'no'} uncommitted changes"


def run_all(box):
    print(f"checkout {REPO}\ncommit   {checkout(box)}", flush=True)
    began, results = time.monotonic(), {}
    for step in STEPS:
        passed = [part for part, result in results.items() if result == "ok"]
        results[step.part] = run_step(box, step, passed)
    failed, not_run = ([part for part, result in results.items() if result == word] for word in ("FAILED", "NOT RUN"))
    print()
    if not_run:
        print(f"INCOMPLETE: {', '.join(not_run)} did not run, so this is no full pass")
    if failed:
        print(f"FAILED: {', '.join(failed)}")
    if not failed and not not_run:
        print(f"PASSED: all {len(results)} parts, in {time.monotonic() - began:.0f} seconds. --verbose shows every command and its output.")
    return FAILED if failed else INCOMPLETE if not_run else 0


def main():
    parser = argparse.ArgumentParser(
        prog="verify.py", description="Run this checkout's scripts and hooks for real, in a temp folder, and check what they print.",
        epilog=f"Exit 0: every part passed. {FAILED}: a result was wrong. {INCOMPLETE}: a part could not run. {INTERRUPTED}: interrupted.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show every command and its full output")
    parser.add_argument("-k", "--keep", action="store_true", help="keep the temp folder and its Rex server, and say how to use and remove them")
    parser.add_argument("--list", action="store_true", help="list the parts it runs, and run nothing")
    args = parser.parse_args()
    if args.list:
        print("\n".join(step.part for step in STEPS))
        return 0
    box, kept = None, False
    try:
        with uninterrupted():
            box = Sandbox(args.verbose)
        code = run_all(box)
        if args.keep:
            box.write_run_and_clean()
            kept = True
            print(f"\nKEPT     {box.root}\n  run a command in the made-up project:  {box.root}/run wf-start acme --dry-run\n"
                  f"  clean up:  {box.root}/clean\n  Never run wf-start there without --dry-run: it would start the real Claude.")
    except KeyboardInterrupt:
        print("\nINTERRUPTED: not every part ran, so this is no pass")
        code = INTERRUPTED
    finally:
        for number in SIGNALS:  # so a second Ctrl-C cannot stop the cleanup
            signal.signal(number, signal.SIG_IGN)
        if box and not kept:
            box.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
