"""Tests for `wf-pull --start`: preparing and closing the sessions there, the task list, and the start here.

Nothing here opens the real Rex. The fake one plays the project's sessions on the other
machine, which it reaches as `REX_SERVER=ssh://other-mac`, and logs what is typed on both.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_wf_pull import FAKE_SSH, NEWER, REPO, SESSION, WfPullTest as Moving  # noqa: E402

FAKE_REX = f"""#!{sys.executable}
import json, os, re, subprocess, sys
from pathlib import Path
args, state = sys.argv[1:], Path(os.environ["FAKE_STATE"])
there = os.environ.get("REX_SERVER") == "ssh://other-mac"
running = Path(os.environ["OTHER_HOME"], os.environ.get("FAKE_KIT_FOLDER", ".claude-addy"), "running.json")
with (state / "rex.log").open("a") as log:
    log.write(json.dumps(["there" if there else "here", *args]) + "\\n")
sessions = json.loads((state / "rex.json").read_text()) if there else {{}}
name = args[args.index("-s") + 1].removeprefix("id-") if "-s" in args else ""
# What is in front in each terminal of a Rex session: the process of the Claude with that name, a shell, or nothing that Rex can say.
fronts = json.loads((state / "front.json").read_text()).get(name, [name]) if (state / "front.json").exists() else [name]
front = fronts[int(args[args.index("-b") + 1].removeprefix("b"))] if "-b" in args else ""

def process(front):
    found = [s["pid"] for s in json.loads(running.read_text()) if s["name"] == front and s.get("pid")]
    return {{"pid": found[0], "name": "claude", "argv0": "claude"}} if found else {{"pid": 9, "name": "zsh", "argv0": "-zsh"}}
if args[:2] == ["session", "ls"]:
    print('{{"sessions": null}}' if "FAKE_REX_NULL" in os.environ else json.dumps({{"sessions": [{{"label": n, "session_id": "id-" + n}} for n in [*sessions, *os.environ.get("FAKE_TWICE_IN_REX", "").split()]]}}))
elif args[:2] == ["block", "ls"]:
    print(json.dumps({{"blocks": [{{"block_id": f"b{{n}}", "flavor": "com.superlogical.terminal.shell"}} for n in range(len(fronts))]}}))
elif args[:2] == ["block", "call"]:
    print(json.dumps({{"foreground": process(front)}} if there and front else {{}}))
elif args[0] == "capture":
    screens = sessions[name] or sys.exit("rex: cannot read the screen")
    if isinstance(screens[0], list):  # what happens there while this screen is read, and the screen
        subprocess.run(["sh", "-e", "-c", screens[0][0]], check=True)
    print(screens[0][1] if isinstance(screens[0], list) else screens[0])
    if len(screens) > 1:
        sessions[name] = screens[1:]
        (state / "rex.json").write_text(json.dumps(sessions))
elif args[0] == "send" and there:
    text = args[-1]
    done = re.search(r"create the file (\\S+\\.done)", text)
    if done and (state / "prepares.sh").exists():  # what the coordinator there does before it says that it is ready
        subprocess.run(["sh", "-e", str(state / "prepares.sh")], check=True, env={{**os.environ, "HOME": os.environ["OTHER_HOME"]}})
    if done and (state / "answer").exists():
        Path(done[1]).parent.mkdir(parents=True, exist_ok=True)
        Path(done[1]).write_text((state / "answer").read_text())
    if text == "/exit" and name not in os.environ.get("FAKE_STAYS_OPEN", "").split():
        running.write_text(json.dumps([s for s in json.loads(running.read_text()) if s.get("pid") != process(front)["pid"]]))
elif args[0] == "new":
    if os.environ.get("FAKE_NEW_FAILS"):
        sys.exit("rex: no room for a new session")
    print(json.dumps({{"session_id": "new", "initial_windows": [{{"block_ids": ["b0"]}}]}}))
elif args[:2] == ["client", "ls"]:
    print('{{"clients": []}}')
"""

FAKE_BD = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
where = "there" if os.environ.get("ON_OTHER") else "here"
args, state = sys.argv[1:], Path(os.environ["FAKE_STATE"])

def all_issues(where):
    if where == "here":  # only a pull brings the issues from there
        return (state / "pulled").read_text() if (state / "pulled").exists() else os.environ.get("FAKE_ISSUES_HERE", "[]")
    # written there by what runs before the coordinator is ready
    return (state / "issues").read_text() if (state / "issues").exists() else os.environ.get("FAKE_ISSUES", '[{{"id": "acme-1", "updated_at": "2026-12-30T10:00:00Z"}}]')

def listed(where):  # an issue that names no labels has every one
    try:
        issues = json.loads(all_issues(where))
    except ValueError:
        issues = None
    if not isinstance(issues, list):
        return all_issues(where)
    label = args[args.index("--label") + 1] if "--label" in args else None
    found = [i for i in issues if (label is None or label in i.get("labels", [label])) and ("--all" in args or i.get("status") != "closed")]
    return json.dumps(found[:int(args[args.index("--limit") + 1]) or None])

assert args[0] == "-C", args
if not Path(args[1]).is_dir():
    sys.exit("Error: cannot change to " + args[1])
assert not [name for name in os.environ if name.startswith("GIT_") and name != "GIT_CONFIG_NOSYSTEM"], "wf-pull's own git settings"
with (state / "bd.log").open("a") as log:
    log.write(" ".join([where, *args[2:]]) + "\\n")
if " ".join([where, *args[2:]]) == os.environ.get("FAKE_BD_FAILS"):
    sys.exit("Error: merge conflict in issues")
elif args[2] == "list":
    print("Warning: the list is a day old", file=sys.stderr)
    print(listed(where))
elif args[2:] == ["dolt", "remote", "list", "--json"]:
    print(os.environ.get("FAKE_REMOTES_" + where.upper(), '[{{"name": "origin", "url": "https://example.com/tasks"}}]'))
elif "FAKE_BD_NOTICE" in os.environ and args[-1] in os.environ.get("FAKE_BD_SKIPS", "pull push"):  # as bd 1.4.0 does when it has no remote or may not use it, with exit 0
    print(os.environ["FAKE_BD_NOTICE"])
else:
    if [where, *args[2:]] == ["here", "dolt", "pull"]:
        (state / "pulled").write_text(all_issues("there"))
    print("Push complete." if args[-1] == "push" else "Pull complete.")
    print(f"Warning: {{args[-1]}} was slow", file=sys.stderr)
"""

QUESTION = "[y/N] "
IDLE, BUSY, PROMPT = "> \n", "* Working... (esc to interrupt)\n", " Do you want to proceed?\n 1. Yes\n esc to cancel\n"


class StartTest(Moving):
    def setUp(self):
        super().setUp()
        tools = self.tmp / "tools"
        for name, text in (("rex", FAKE_REX), ("bd", FAKE_BD), ("python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.env |= {"FAKE_STATE": str(self.state), "WF_PULL_POLL_SECONDS": "0.05", "PDLC_PROMPT_SECONDS": "0.1"}
        (self.state / "answer").write_text("ready\n")
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
        for home in (self.here, self.there):
            (home / "code/tasks").mkdir(parents=True)
            self.write(home / ".config/pdlc/inbox.toml", 'kit = "main"\ntasks = "~/code/tasks"\n')

        # A guard that works on this machine, so that wf-check passes.
        printed = subprocess.run([sys.executable, str(REPO / "bin/wf-init"), "--install-guard", "--python", sys.executable],
                                 env=self.env, check=True, capture_output=True, text=True).stdout
        command = json.loads(printed[printed.index("\n{") + 1:])["hooks"][0]["command"]
        guard = {"matcher": "Bash|Monitor", "hooks": [{"type": "command", "command": command, "onFailure": "block"}]}
        for config in (".claude", ".claude-addy"):
            self.write(self.here / config / "settings.json", json.dumps({"hooks": {"PreToolUse": [guard]}}))

    def open_there(self, **sessions):
        self.write(self.there / ".claude-addy/running.json", json.dumps([
            {"name": name, "cwd": str(self.repo), "status": "idle", "pid": 101 + n} for n, name in enumerate(sessions)]))
        (self.state / "rex.json").write_text(json.dumps(sessions))

    def also_open(self, *more, screens=(IDLE,), during_the_wait=False):
        """More sessions there, as pairs of a name and a folder. Rex has each one that has a name."""
        running, rex = self.there / ".claude-addy/running.json", self.state / "rex.json"
        entries = json.loads(running.read_text())
        entries += [{"name": name, "cwd": str(folder), "status": "idle", "pid": 101 + len(entries) + n} for n, (name, folder) in enumerate(more)]
        names = json.loads(rex.read_text()) | {name: list(screens) for name, _ in more if name}
        if during_the_wait:
            self.write(self.state / "running.later", json.dumps(entries))
            self.write(self.state / "rex.later", json.dumps(names))
            self.prepares(f"cp {self.state}/running.later {running}\ncp {self.state}/rex.later {rex}\n")
        else:
            running.write_text(json.dumps(entries))
            rex.write_text(json.dumps(names))

    def in_front(self, **fronts):
        """What is in front in each terminal of a Rex session there: the name of a Claude session, "a shell", or "" when Rex cannot say."""
        self.write(self.state / "front.json", json.dumps(fronts))

    def now_open(self, change):
        """A shell command that changes the open sessions there, to what `change` makes of the entries of now."""
        running = self.there / ".claude-addy/running.json"
        changed = self.state / f"running.changed-{len(list(self.state.glob('running.changed-*')))}"  # so that a test can have more than one
        self.write(changed, json.dumps(change(json.loads(running.read_text()))))
        return f"cp {changed} {running}"

    def replaced(self, name, without=()):
        """Such a command: the session is closed, and a new one with its name is open."""
        return self.now_open(lambda entries: [{**s, "pid": 999} if s["name"] == name else s for s in entries if s["name"] not in without])

    def now_says(self, name, **says):
        """Such a command: from then on, Claude Code there says this of a session, whatever its screen shows."""
        return self.now_open(lambda entries: [{**s, **says} if s["name"] == name else s for s in entries])

    def run_there(self, command):
        subprocess.run(command.split(), check=True)

    def start(self, *more, project="acme", answer="y\n", earlier=(), **env):
        """Run it in a terminal where the owner types the answer once the question is on the screen.

        `earlier` has what comes before that: pairs of a text to wait for, and what the owner types then, a signal, or a function.
        """
        cues = [*earlier, (QUESTION, answer)]
        owner, terminal = os.openpty()
        shown = ""

        def signals():  # a test run in the background ignores some of them, and wf-pull would inherit that
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(number, signal.SIG_DFL)

        with tempfile.TemporaryFile("w+") as errors:
            command = [sys.executable, str(REPO / "bin/wf-pull"), project, "--from", "other-mac", "--start", *more]
            process = subprocess.Popen(command, env={**self.env, **env}, cwd=self.here, stdin=terminal, stdout=subprocess.PIPE, stderr=errors, preexec_fn=signals)
            late = threading.Timer(120, process.kill)
            late.start()
            try:
                while text := os.read(process.stdout.fileno(), 4096):
                    shown += text.decode()
                    while cues and cues[0][0] in shown:
                        _, now = cues.pop(0)
                        if isinstance(now, str):
                            os.write(owner, now.encode())
                        elif callable(now):
                            now()
                        else:
                            process.send_signal(now)
                    if shown.count(QUESTION) > 1:  # a second question gets no answer, or it would wait for ever
                        os.write(owner, b"\x04")
                process.wait()
            finally:
                late.cancel()
                process.stdout.close()
                os.close(owner)
                os.close(terminal)
            errors.seek(0)
            self.asked = shown.count(QUESTION)
            return subprocess.CompletedProcess(command, process.returncode, shown, errors.read())

    def prepares(self, script):
        """What the coordinator there does before it says that it is ready."""
        self.write(self.state / "prepares.sh", script)

    def typed(self, where="there"):
        log = self.state / "rex.log"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [(call[call.index("-s") + 1], call[-1]) for call in calls if call[0] == where and call[1] == "send" and call[-1] != "\r"]

    def closed(self):
        return [name for name, text in self.typed() if text == "/exit"]

    def beads(self):
        log = self.state / "bd.log"
        return [line for line in log.read_text().splitlines() if " list " not in line] if log.exists() else []

    def assert_stopped(self, result, *texts):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for text in texts:
            self.assertIn(text, result.stdout + result.stderr)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.typed("here"), [])

    def test_does_the_whole_move(self):
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        first, *rest = self.typed()
        self.assertEqual(first[0], "id-acme-coordinator")
        self.assertIn("Prepare for the transfer", first[1])
        self.assertNotIn("\n", first[1])
        self.assertIn(str(self.new), first[1])
        self.assertEqual(rest, [("id-acme-advisor", "/exit"), ("id-acme-coordinator", "/exit")])  # the coordinator last
        self.assertEqual(self.beads(), ["there dolt pull", "there dolt push", "here dolt pull"])
        self.assertTrue((self.new / ".claude/advisor/handoff.md").exists())
        (_, started), = self.typed("here")
        self.assertIn("claude-kit addy --resume", started)
        self.assertIn("Started" if "Started" in result.stdout else "Resumed", result.stdout)
        self.assertNotIn("Start it with", result.stdout)

    def test_the_question_names_all_that_the_yes_does(self):
        """The list holds the owner's other projects too, and the push sends their changes."""
        both, push = {"acme-coordinator": [IDLE], "acme-advisor": [IDLE]}, "Push your beads task list on other-mac, with the changes of your other projects"
        cases = {
            "open, and a list": (both, {}, "Close them, push your beads task list on other-mac, with the changes of your other projects, and move the project here? "),
            "open, and no list": (both, {"FAKE_ISSUES": "[]"}, "Close them, and move the project here? "),
            "a list, and nothing open": ({}, {}, f"{push}, and move the project here? "),
        }
        for name, (open_now, env, question) in cases.items():
            with self.subTest(name):
                self.open_there(**open_now)
                for file in ("rex.log", "bd.log"):
                    (self.state / file).unlink(missing_ok=True)
                result = self.start(answer="n\n", **env)
                self.assert_stopped(result, "Nothing was closed, pushed or moved.")
                self.assertIn("\n" + question + QUESTION, "\n" + result.stdout)
                self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 1))
                self.assertEqual("expects a move" in result.stderr, bool(open_now))

    def test_with_nothing_open_it_sends_nothing_and_asks_before_the_push(self):
        self.open_there()
        result = self.start()
        self.assertEqual((result.returncode, self.typed(), self.asked), (0, [], 1), result.stderr)
        self.assertEqual(self.beads(), ["there dolt pull", "there dolt push", "here dolt pull"])
        self.assertEqual(len(self.typed("here")), 1)

    def test_with_nothing_to_close_or_push_it_asks_nothing_and_needs_no_terminal(self):
        self.open_there()
        result = self.pull("acme", "--from", "other-mac", "--start", FAKE_ISSUES="[]")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertNotIn(QUESTION, result.stdout)
        self.assertEqual((self.typed(), self.beads(), len(self.typed("here"))), ([], [], 1))

    def test_finds_a_list_that_got_its_first_issue_of_the_project_while_it_waited(self):
        self.prepares(f"""echo '[{{"id": "acme-1", "updated_at": "2026-12-30T10:00:00Z"}}]' > {self.state}/issues\n""")
        self.assert_stopped(self.start(answer="n\n", FAKE_ISSUES="[]"), "Close them, push your beads task list")

    def test_says_once_that_there_is_no_task_list(self):
        (self.here / ".config/pdlc/inbox.toml").unlink()
        result = self.start()
        self.assertEqual((result.returncode, self.beads()), (0, []), result.stderr)
        self.assertEqual(result.stdout.count("No task list is brought up to date"), 1)

    def test_asks_before_the_push_when_the_sessions_were_closed_by_hand(self):
        self.prepares(f"echo '[]' > {self.there}/.claude-addy/running.json\n")
        result = self.start(answer="n\n")
        self.assert_stopped(result, "\nPush your beads task list on other-mac", "expects a move")
        self.assertEqual((self.closed(), self.beads()), ([], []))

    def test_closes_nothing_without_a_yes(self):
        for answer in ("n\n", "\n", "\x04"):
            with self.subTest(answer):
                result = self.start(answer=answer)
                self.assert_stopped(result, "acme-advisor", "Nothing was closed")
                self.assertEqual(self.closed(), [])

    def test_what_was_typed_before_the_question_is_no_answer(self):
        """Such as the answer to a question of a session there, which wf-pull shows while it waits."""
        for early in ("y\n", "y"):  # the terminal holds a line with no end back, and the Enter that comes later would end it
            with self.subTest(early):
                self.open_there(**{"acme-coordinator": [IDLE, IDLE, IDLE, PROMPT, PROMPT, IDLE], "acme-advisor": [IDLE]})
                result = self.start(earlier=[("asks something", early)], answer="\n")
                self.assertIn(PROMPT, result.stdout)
                self.assert_stopped(result, "Nothing was closed")
                self.assertEqual((self.closed(), self.asked), ([], 1))

    def test_a_signal_stops_it_at_once_while_it_waits_and_while_it_asks(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            for moment in ("write everything down", QUESTION):
                with self.subTest(number.name, moment=moment):
                    (self.state / "answer").unlink(missing_ok=True)
                    if moment == QUESTION:
                        (self.state / "answer").write_text("ready\n")
                    result = self.start(earlier=[(moment, number)], answer="")
                    self.assert_stopped(result, "wf-pull: stopped\n")
                    self.assertEqual((self.closed(), self.beads()), ([], []))

    def test_shows_what_the_coordinator_still_needs(self):
        (self.state / "answer").write_text("Shall I commit the logo?\n")
        self.assert_stopped(self.start(), "Shall I commit the logo?", "Nothing was closed")
        self.assertEqual(self.closed(), [])

    def test_shows_an_open_question_and_goes_on_after_the_answer(self):
        self.open_there(**{"acme-coordinator": [IDLE, IDLE, IDLE, PROMPT, PROMPT, PROMPT, IDLE], "acme-advisor": [IDLE]})
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("acme-coordinator asks something"), 1, result.stdout)
        self.assertIn("Do you want to proceed?", result.stdout)

    def test_shows_each_new_question_of_a_session_once(self):
        second = PROMPT.replace("proceed", "delete the folder")
        chosen = PROMPT.replace(" 1. Yes", " \u276f 1. Yes\n   2. No"), PROMPT.replace(" 1. Yes", "   1. Yes\n \u276f 2. No")
        def ticking(question, *times):
            return [f" Another agent works ({time})\n{question}" for time in times]

        seconds, minute = [f"{n}s" for n in range(6)], ["58s", "59s", "1m 0s", "1m 1s", "1m 2s", "1m 3s"]
        cases = {  # the screens of the advisor while wf-pull waits, and how often each question is shown
            "right after the first": ([PROMPT] * 3 + [second] * 4, 1, 1),
            "after one look at the first": ([PROMPT] + [second] * 4, 0, 1),
            "the first one comes back": ([PROMPT] * 2 + [second] * 2 + [PROMPT] * 2, 2, 1),
            "the same one again, after an answer": ([PROMPT] * 3 + [BUSY] + [PROMPT] * 3, 2, 0),
            "the owner moves between the answers": ([chosen[0]] * 3 + [chosen[1]] * 3, 1, 0),
            "something above it changes at every look": (ticking(PROMPT, *seconds), 1, 0),
            "such a line, and a second question right after the first": (ticking(PROMPT, *seconds[:3]) + ticking(second, *seconds), 1, 1),
            "such a line goes from seconds to minutes": (ticking(PROMPT, *minute), 1, 0),
        }
        for name, (screens, first_shown, second_shown) in cases.items():
            with self.subTest(name):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE, *screens, IDLE]})
                result = self.start(answer="n\n")
                self.assert_stopped(result, "Nothing was closed")
                shown = result.stdout.count("Do you want to proceed?"), result.stdout.count("Do you want to delete the folder?")
                self.assertEqual(shown, (first_shown, second_shown), result.stdout)
                self.assertEqual(result.stdout.count("acme-advisor asks something"), first_shown + second_shown)

    def test_waits_while_a_session_works(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [BUSY] * 4 + [IDLE]})
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("acme-advisor is still working", result.stdout)

    def test_stops_when_it_takes_too_long(self):
        (self.state / "answer").unlink()
        self.assert_stopped(self.start(WF_PULL_WAIT_SECONDS="1"), "acme-coordinator has not said that it is ready", "Nothing was closed")
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [BUSY]})
        (self.state / "answer").write_text("ready\n")
        self.assert_stopped(self.start(WF_PULL_WAIT_SECONDS="1"), "acme-advisor is still working", "Nothing was closed")
        self.assertEqual(self.closed(), [])

    # A look that fails while it waits. wf-pull looks again, for as long as WF_PULL_LOST_SECONDS says.

    TRIES = "A look at other-mac failed, and wf-pull keeps trying for up to "

    def lose_connection(self, tool, command, looks=(1,), since=""):
        """ssh or rex, and no longer the other one, loses the connection at these of its calls with this command, and says what the real one says then.

        It counts the calls from when a text with `since` in it was typed there. Each one adds a letter to the file that this gives back.
        """
        count, log = self.state / "calls", self.state / "rex.log"
        count.write_text("")
        log.touch()
        unreachable = "ssh: connect to host other-mac port 22: Network is unreachable"
        code, says, before = {
            "ssh": (255, unreachable, "other = os.environ"),
            "rex": (4, f"Error: REX_SERVER: connecting to Rex server ssh://other-mac: ssh could not connect to the host (ssh://other-mac): {unreachable}", "running = Path("),
        }[tool]
        fakes = {"ssh": FAKE_SSH, "rex": FAKE_REX}
        fakes[tool] = fakes[tool].replace(before, f"""if {command!r} in " ".join(sys.argv) and (not {since!r} or {since!r} in open({str(log)!r}).read()):
    with open({str(count)!r}, "a") as calls:
        calls.write("x")
    if os.path.getsize({str(count)!r}) in {looks!r}:
        print({says!r}, file=sys.stderr)
        sys.exit({code})
{before}""", 1)
        for name, text in fakes.items():
            (self.tmp / "tools" / name).write_text(text)
        return count

    def lose_in_the_wait(self, looks):
        """At the done file, which wf-pull reads once in each look, and only while it waits."""
        return self.lose_connection("ssh", "/reports/move-", looks)

    def assert_gave_up(self, result, *shown):
        self.assert_stopped(result, *shown, "Nothing was closed or moved.")
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_goes_on_after_a_lost_connection_while_it_waits(self):
        cases = {
            "the done file": ("ssh", "/reports/move-"), "the list of sessions": ("ssh", "agents --json"),
            "the list of Rex": ("rex", "session ls"), "a screen": ("rex", "capture -s id-acme-advisor"),
        }
        for name, (tool, command) in cases.items():
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.lose_connection(tool, command, since="create the file")
                result = self.start(answer="n\n")
                self.assert_stopped(result, "stopped, as you asked")
                line, = [line for line in result.stdout.splitlines() if "failed" in line]
                self.assertTrue(line.startswith(f"{self.TRIES}60 seconds. The reason: "), line)
                self.assertIn("ssh: connect to host other-mac port 22: Network is unreachable", line)

    def test_moves_after_a_lost_connection_while_it_waits(self):
        self.lose_in_the_wait((1, 2, 3))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr, result.stdout.count(self.TRIES)), (0, "", 1), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_shows_a_reason_that_is_not_utf_8(self):
        self.lose_in_the_wait((1,))
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("        sys.exit(255)", '        os.write(2, b"caf\\xe9 is closed\\n")\n        sys.exit(255)'))
        result = self.start(answer="n\n", PYTHONIOENCODING="utf-8:strict")  # as in a terminal
        self.assert_stopped(result, "stopped, as you asked", "Network is unreachable caf? is closed\n")

    def test_gives_up_when_the_looks_fail_for_too_long(self):
        self.lose_in_the_wait(range(1, 10**6))
        result = self.start(WF_PULL_LOST_SECONDS="0.5")
        self.assert_gave_up(result)
        self.assertRegex(result.stderr, (
            r"\Awf-pull: a command on other-mac failed: ssh: connect to host other-mac port 22: Network is unreachable\n"
            r"The looks at other-mac failed for \d+ seconds, so wf-pull gave up\. Nothing was closed or moved\. "
            r"Run wf-pull again when other-mac can be reached\.\n\Z"))
        self.assertEqual(result.stdout.count(self.TRIES), 1, result.stdout)

    def test_gives_up_with_the_reason_when_the_rex_session_is_gone(self):
        """wf-session ends with 1 then too, as for a lost connection."""
        self.write(self.state / "rex.later", json.dumps({"acme-coordinator": [IDLE]}))
        self.prepares(f"cp {self.state}/rex.later {self.state}/rex.json\n")
        self.assert_gave_up(self.start(WF_PULL_LOST_SECONDS="0"), "no Rex session labelled acme-advisor", self.TRIES)

    def test_a_look_that_works_starts_the_limit_again(self):
        """With a limit of 0, the second failed look in a row ends it, however fast the looks are."""
        for looks, lines in (((1,), 1), ((1, 3), 2), ((1, 2), None)):
            with self.subTest(looks=looks):
                count = self.lose_in_the_wait(looks)
                result = self.start(answer="n\n", WF_PULL_LOST_SECONDS="0")
                if lines:
                    self.assert_stopped(result, "stopped, as you asked")
                    self.assertEqual(result.stdout.count(self.TRIES), lines, result.stdout)
                else:
                    self.assert_gave_up(result, "so wf-pull gave up")
                    self.assertEqual(count.read_text(), "xx")

    def test_two_idle_looks_in_a_row_come_after_a_failed_one(self):
        count = self.lose_in_the_wait((2,))
        self.assert_stopped(self.start(answer="n\n"), "stopped, as you asked")
        self.assertEqual(count.read_text(), "xxxx")  # idle, failed, idle, idle

    def test_a_failed_look_shows_no_question_again(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE, *[PROMPT] * 5, IDLE]})
        self.lose_in_the_wait((3, 5))
        result = self.start(answer="n\n")
        self.assert_stopped(result, "stopped, as you asked")
        self.assertEqual((result.stdout.count(self.TRIES), result.stdout.count("acme-advisor asks something")), (2, 1), result.stdout)

    def test_a_question_that_a_failed_look_saw_counts_for_nothing(self):
        """A question is shown at the second look at it. The coordinator is the last one in each look, and the message reads its screen once more."""
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE, PROMPT, PROMPT, IDLE]})
        self.lose_connection("rex", "capture -s id-acme-coordinator", (2,), since="create the file")
        result = self.start(answer="n\n")
        self.assert_stopped(result, "stopped, as you asked")
        self.assertEqual((result.stdout.count(self.TRIES), result.stdout.count("asks something")), (1, 0), result.stdout)

    def test_the_time_limit_holds_while_looks_fail(self):
        for name, looks in {"every second one": range(1, 10**6, 2), "all": range(1, 10**6)}.items():
            with self.subTest(name):
                self.lose_in_the_wait(looks)
                result = self.start(WF_PULL_WAIT_SECONDS="1")
                self.assert_gave_up(result, "the last look at other-mac failed (", "Network is unreachable), after 0 minutes.")

    def test_another_failure_while_it_waits_stops_it_at_once(self):
        self.prepares(f"touch {self.state}/told\n")
        claude = self.tmp / "tools/claude"
        claude.write_text(claude.read_text().replace("running = Path", f"""if "ON_OTHER" in os.environ and os.path.exists({str(self.state / 'told')!r}):
    os.unlink({str(self.state / 'told')!r})
    sys.exit("agents: broken")
running = Path""", 1))
        result = self.start()
        self.assert_stopped(result, "cannot tell which sessions are open on other-mac", "agents: broken")
        self.assertEqual((result.stdout.count(self.TRIES), self.closed(), self.asked), (0, [], 0))

    def test_what_the_coordinator_needs_stops_it_before_a_look_can_fail(self):
        (self.state / "answer").write_text("Shall I commit the logo?\n")
        self.lose_connection("ssh", "agents --json", since="create the file")
        result = self.start()
        self.assert_gave_up(result, "Shall I commit the logo?")
        self.assertNotIn(self.TRIES, result.stdout)

    def test_a_lost_connection_outside_the_wait_stops_it_at_once(self):
        cases = {"while the message is sent": ("rex", "capture -s id-acme-coordinator"), "between the wait and the question": ("ssh", "claude-kit kits")}
        for name, (tool, command) in cases.items():
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.lose_connection(tool, command, since="create the file")
                result = self.start()
                self.assert_stopped(result, "Network is unreachable")
                self.assertEqual((result.stdout.count(self.TRIES), self.closed(), self.asked), (0, [], 0))

    def test_types_nothing_into_a_coordinator_that_asks_something(self):
        self.open_there(**{"acme-coordinator": [PROMPT]})
        self.assert_stopped(self.start(), "a prompt is open in acme-coordinator")
        self.assertEqual(self.typed(), [])

    # After the yes. A session is read once before the message, and twice after it. The coordinator is read twice more when the message goes out.

    def assert_closed_nothing(self, result, *shown):
        self.assert_stopped(result, *shown, "nothing was closed, pushed or moved")
        self.assertEqual(result.stderr.lower().count("nothing was closed"), 1, result.stderr)
        self.assertEqual((self.closed(), self.beads()), ([], []))

    def test_a_coordinator_that_works_again_after_the_yes_closes_no_other_session(self):
        self.open_there(**{"acme-coordinator": [IDLE] * 5 + [BUSY], "acme-advisor": [IDLE], "acme-build-1": [IDLE]})
        self.assert_closed_nothing(self.start(), "acme-coordinator on other-mac is not idle any more")
        self.assertEqual(self.asked, 1)

    def test_a_session_that_looks_idle_for_a_moment_after_the_yes_is_not_closed(self):
        for state, screen in (("busy", BUSY), ("prompt", PROMPT)):
            with self.subTest(state):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 4 + [screen]})
                self.assert_closed_nothing(self.start(), "acme-advisor on other-mac is not idle any more")

    def test_waits_between_the_two_looks_after_the_yes(self):
        look = [f"python3 -c 'import time; print(time.time())' >> {self.state}/looks", IDLE]
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 3 + [look, look, IDLE]})
        self.assertEqual(self.start(WF_PULL_POLL_SECONDS="2").returncode, 0)
        first, second = map(float, (self.state / "looks").read_text().split())
        self.assertGreaterEqual(second - first, 2)

    def test_a_session_that_works_again_right_before_it_is_closed_stays_open(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 5 + [BUSY]})
        self.assert_stopped(self.start(), "acme-advisor on other-mac is not idle any more, so it was not closed")
        self.assertEqual((self.closed(), self.beads()), ([], []))

    def assert_says_once_what_is_closed(self, result, said, *shown):
        self.assert_stopped(result, *shown)
        self.assertTrue(result.stderr.endswith(f"\n{said}\n"), result.stderr)
        self.assertEqual(len(re.findall("closed already|nothing was closed|no other session was closed", result.stderr.lower())), 1, result.stderr)
        self.assertEqual(self.beads(), [])

    def test_a_lost_connection_before_the_first_close_closes_nothing(self):
        for name, (tool, command) in {"the list of sessions": ("ssh", "agents --json"), "the list of Rex": ("rex", "session ls"), "a screen": ("rex", "capture")}.items():
            with self.subTest(name):
                self.lose_connection(tool, command, looks=())
                result = self.start(earlier=[(QUESTION, lambda: self.lose_connection(tool, command))])
                self.assert_says_once_what_is_closed(result, "Nothing was closed, pushed or moved.", "Network is unreachable")
                self.assertEqual((self.closed(), self.asked), ([], 1))

    def test_a_lost_connection_once_one_is_closed_names_it(self):
        """The first list after an /exit shows that the session is gone. Two more come before the next /exit."""
        cases = {
            "the list of sessions": ("ssh", "agents --json", (2,)), "the list right before the text goes in": ("ssh", "agents --json", (3,)),
            "the screen of the next one": ("rex", "capture -s id-acme-coordinator", (1,)),
        }
        for name, case in cases.items():
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                self.lose_connection(*case, since="/exit")
                result = self.start()
                self.assert_says_once_what_is_closed(result, "Nothing was moved. Closed already: acme-advisor.", "Network is unreachable")
                self.assertEqual(self.closed(), ["id-acme-advisor"])

    def test_a_lost_connection_right_after_an_exit_says_what_it_knows(self):
        """wf-session reads the screen once more after it types, and the fourth list comes after the /exit of the coordinator."""
        unseen = "{} may have got /exit, and wf-pull did not see it close. "
        first, second = unseen.format("acme-advisor") + "No other session was closed, and nothing was moved.", unseen.format("acme-coordinator") + "Nothing was moved. Closed already: acme-advisor."
        cases = {
            "the list of sessions": ("ssh", "agents --json", (1,), first), "the screen": ("rex", "capture -s id-acme-advisor", (1,), first),
            "the list, after one is closed": ("ssh", "agents --json", (4,), second),
        }
        for name, (*case, said) in cases.items():
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                self.lose_connection(*case, since="/exit")
                self.assert_says_once_what_is_closed(self.start(), said, "Network is unreachable")
                self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"][:1 + (said == second)])

    def test_an_exit_that_was_not_typed_is_not_named_as_one_that_may_have_come(self):
        """A screen is read for the seventh time right before /exit is typed there."""
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 6 + [PROMPT]})
        self.assert_says_once_what_is_closed(self.start(), "Nothing was closed, pushed or moved.", "a prompt is open in acme-advisor, so nothing was typed")
        self.assertEqual(self.closed(), [])

    def test_names_what_is_closed_when_the_next_one_works_or_does_not_close(self):
        """The screen of the coordinator is read for the eighth time right before its /exit."""
        cases = {
            "it works": ([IDLE] * 7 + [BUSY], {}, "acme-coordinator on other-mac is not idle any more, so it was not closed", ""),
            "it does not close": ([IDLE], {"FAKE_STAYS_OPEN": "acme-coordinator", "WF_PULL_CLOSE_SECONDS": "0.5"}, "acme-coordinator did not close on other-mac within ",
                                  "acme-coordinator may have got /exit, and wf-pull did not see it close. "),
        }
        for name, (screens, env, shown, unseen) in cases.items():
            with self.subTest(name):
                self.open_there(**{"acme-coordinator": screens, "acme-advisor": [IDLE]})
                self.assert_says_once_what_is_closed(self.start(**env), f"{unseen}Nothing was moved. Closed already: acme-advisor.", shown)

    def test_a_session_that_opens_while_it_asks_closes_nothing(self):
        cases = {"one of its roles": ("acme-build-1", "the question did not name"), "another one": ("review", "wf-pull does not close")}
        for name, (session, shown) in cases.items():
            for others in ({"acme-coordinator": [IDLE], "acme-advisor": [IDLE]}, {}):
                with self.subTest(name, open_before=list(others)):
                    self.open_there(**others)
                    result = self.start(earlier=[(QUESTION, lambda: self.also_open((session, self.repo)))])
                    self.assert_stopped(result, shown, f":\n  {session}, in {self.repo}\n")
                    self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 1))

    def test_a_session_that_opens_between_the_two_looks_after_the_yes_closes_nothing(self):
        self.also_open(("acme-build-1", self.repo), during_the_wait=True)
        (self.state / "prepares.sh").unlink()
        opens = f"cp {self.state}/running.later {self.there}/.claude-addy/running.json"
        names = {"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 3 + [[opens, IDLE], IDLE], "acme-build-1": [IDLE]}
        (self.state / "rex.json").write_text(json.dumps(names))
        self.assert_stopped(self.start(), f"that the question did not name:\n  acme-build-1, in {self.repo}\nNothing was closed, pushed or moved.")
        self.assertEqual((self.closed(), self.beads()), ([], []))

    def test_a_session_of_the_project_that_opens_during_the_wait_closes_nothing(self):
        """Nobody told it to write anything down."""
        for state, screen in (("idle", IDLE), ("busy", BUSY)):
            with self.subTest(state):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                self.also_open(("acme-build-1", self.repo), screens=[screen], during_the_wait=True)
                result = self.start()
                self.assert_stopped(result, f"after the message went out:\n  acme-build-1, in {self.repo}\n", "Nothing was closed")
                self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_a_session_that_is_gone_after_the_yes_gets_nothing(self):
        running = self.there / ".claude-addy/running.json"

        def closes(name):
            running.write_text(json.dumps([session for session in json.loads(running.read_text()) if session["name"] != name]))
            names = json.loads((self.state / "rex.json").read_text())
            (self.state / "rex.json").write_text(json.dumps({other: screens for other, screens in names.items() if other != name}))

        result = self.start(earlier=[(QUESTION, lambda: closes("acme-advisor"))])
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-coordinator"])

    def test_a_session_that_closes_between_the_two_looks_after_the_yes_gets_nothing(self):
        running = self.there / ".claude-addy/running.json"
        self.write(self.state / "running.later", json.dumps(json.loads(running.read_text())[:1]))
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 3 + [[f"cp {self.state}/running.later {running}", IDLE]]})
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.closed(), ["id-acme-coordinator"])

    # A session is known by its process. A new one with the same name is another one, and nobody told it to write anything down.

    def test_a_session_that_was_replaced_closes_nothing(self):
        during, question = "opened after the message went out", "that the question did not name"
        for name in ("acme-advisor", "acme-coordinator"):
            for moment, shown in (("during the wait", during), ("while it asks", question), ("between the two looks after the yes", question)):
                with self.subTest(name, moment=moment):
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    (self.state / "prepares.sh").unlink(missing_ok=True)
                    replace, earlier = self.replaced(name), []
                    if moment == "during the wait":
                        self.prepares(replace)
                    elif moment == "while it asks":
                        earlier = [(QUESTION, lambda: subprocess.run(replace.split(), check=True))]
                    else:
                        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 3 + [[replace, IDLE], IDLE]}))
                    self.assert_stopped(self.start(earlier=earlier), f"{shown}:\n  {name}, in {self.repo}\n", "Nothing was closed, pushed or moved")
                    self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], int(shown == question)))

    def test_a_session_that_was_replaced_right_before_its_exit_gets_nothing(self):
        names = {"acme-coordinator": [IDLE], "acme-build-1": [IDLE], "acme-advisor": [IDLE]}
        self.open_there(**names)
        replace = self.replaced("acme-advisor", without=["acme-build-1"])
        (self.state / "rex.json").write_text(json.dumps({**names, "acme-advisor": [IDLE] * 5 + [[replace, IDLE], IDLE]}))
        result = self.start()
        self.assert_stopped(result, f":\n  acme-advisor, in {self.repo}\n", "Nothing was moved. Closed already: acme-build-1.")
        self.assertEqual(result.stderr.count("Closed already"), 1)
        self.assertEqual((self.closed(), self.beads()), (["id-acme-build-1"], []))

    def test_a_session_that_is_gone_right_before_its_exit_gets_nothing(self):
        gone = self.now_open(lambda entries: entries[:1])
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 5 + [[gone, IDLE]]})
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-coordinator"])

    def test_a_session_that_is_gone_with_its_rex_session_while_another_one_closes_gets_nothing(self):
        """The eighth reading of the advisor's screen comes once /exit is typed there."""
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE], "acme-build-1": [IDLE]})
        closes = self.now_open(lambda entries: entries[:1])
        self.write(self.state / "rex.later", json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE]}))
        closes += f"; cp {self.state}/rex.later {self.state}/rex.json"
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 7 + [[closes, IDLE]], "acme-build-1": [IDLE]}))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])
        self.assertNotIn("Closing acme-build-1", result.stdout)

    def test_a_session_that_changed_its_folder_in_the_project_is_the_same_one(self):
        move = self.now_open(lambda entries: [{**s, "cwd": str(self.build)} for s in entries])
        result = self.start(earlier=[(QUESTION, lambda: subprocess.run(move.split(), check=True))])
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    # Claude Code says too whether a session is idle. A screen that is scrolled up reads as idle while the session works, or asks something.

    def test_waits_while_claude_code_says_that_a_session_works(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
        idle = self.now_says("acme-advisor", status="idle")
        self.run_there(self.now_says("acme-advisor", status="busy"))
        self.assert_stopped(self.start(WF_PULL_WAIT_SECONDS="1"), "acme-advisor is still working, after", "Nothing was closed")
        self.assertEqual((self.closed(), self.asked), ([], 0))
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 6 + [[idle, IDLE], IDLE]}))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(result.stdout.count("acme-advisor is still working"), 1, result.stdout)
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_names_a_session_once_that_waits_while_its_screen_shows_no_question(self):
        for name in ("acme-advisor", "acme-coordinator"):
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                idle = self.now_says(name, status="idle")
                self.prepares(self.now_says(name, status="waiting", waitingFor="dialog open"))
                (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 6 + [[idle, IDLE], IDLE]}))
                result = self.start()
                self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
                self.assertEqual(result.stdout.count(f"{name} waits for you on other-mac (dialog open)"), 1, result.stdout)
                self.assertLess(result.stdout.index("dialog open"), result.stdout.index(QUESTION))
                self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_names_a_session_again_that_waits_for_something_else_after_an_answer(self):
        waits, idle = self.now_says("acme-advisor", status="waiting", waitingFor="dialog open"), self.now_says("acme-advisor", status="idle")
        self.prepares(waits)
        screens = [IDLE] * 4 + [[idle, IDLE], [waits, IDLE]] + [IDLE] * 3 + [[idle, IDLE], IDLE]
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": screens}))
        result = self.start(answer="n\n")
        self.assert_stopped(result, "Nothing was closed")
        self.assertEqual(result.stdout.count("acme-advisor waits for you on other-mac (dialog open)"), 2, result.stdout)

    def test_a_session_that_waits_for_too_long_closes_nothing(self):
        self.prepares(self.now_says("acme-advisor", status="waiting", waitingFor="dialog open"))
        self.assert_stopped(self.start(WF_PULL_WAIT_SECONDS="1"), "acme-advisor waits for you (dialog open), after", "Nothing was closed")
        self.assertEqual((self.closed(), self.asked), ([], 0))

    def test_an_answer_between_the_status_and_the_screen_names_nothing(self):
        """Claude Code says waiting, and by the time its screen is read the owner has answered."""
        idle = self.now_says("acme-advisor", status="idle")
        self.prepares(self.now_says("acme-advisor", status="waiting", waitingFor="permission prompt"))
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE, PROMPT, PROMPT, [idle, IDLE], IDLE]}))
        result = self.start(answer="n\n")
        self.assert_stopped(result, "Nothing was closed")
        self.assertEqual((result.stdout.count("acme-advisor asks something"), result.stdout.count("waits for you")), (1, 0), result.stdout)

    def test_a_session_that_claude_code_calls_busy_after_the_yes_closes_nothing(self):
        """The fourth reading of the advisor's screen is the first look after the yes."""
        for moment in ("at the first look", "only at the second one"):
            for status in ("busy", "waiting"):
                with self.subTest(moment, status=status):
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    works, earlier = self.now_says("acme-advisor", status=status), []
                    if moment == "at the first look":
                        earlier = [(QUESTION, lambda: self.run_there(works))]
                    else:
                        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 3 + [[works, IDLE], IDLE]}))
                    self.assert_closed_nothing(self.start(earlier=earlier), "acme-advisor on other-mac is not idle any more")
                    self.assertEqual(self.asked, 1)

    def test_a_session_that_works_while_its_screen_is_read_right_before_its_exit_stays_open(self):
        names = {"acme-coordinator": [IDLE], "acme-build-1": [IDLE], "acme-advisor": [IDLE]}
        self.open_there(**names)
        works = self.now_open(lambda entries: [{**s, "status": "busy"} if s["name"] == "acme-advisor" else s for s in entries if s["name"] != "acme-build-1"])
        (self.state / "rex.json").write_text(json.dumps({**names, "acme-advisor": [IDLE] * 5 + [[works, IDLE], IDLE]}))
        self.assert_stopped(self.start(), "acme-advisor on other-mac is not idle any more, so it was not closed, and nothing was moved")
        self.assertEqual((self.closed(), self.beads()), (["id-acme-build-1"], []))

    def test_a_coordinator_that_waits_gets_no_message(self):
        self.run_there(self.now_says("acme-coordinator", status="waiting", waitingFor="permission prompt"))
        for more in ((), ("--dry-run",)):
            with self.subTest(more=more):
                self.assert_sends_nothing(self.start(*more), "acme-coordinator on other-mac waits for you (permission prompt), so nothing was sent")
        self.run_there(self.now_says("acme-coordinator", waitingFor=None))
        self.assert_sends_nothing(self.start(), "acme-coordinator on other-mac waits for you (an answer), so nothing was sent")

    def test_a_coordinator_that_works_gets_the_message(self):
        self.prepares(self.now_says("acme-coordinator", status="idle"))
        self.run_there(self.now_says("acme-coordinator", status="busy"))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_a_session_with_no_status_sends_nothing(self):
        running = self.there / ".claude-addy/running.json"
        plain = self.pull()
        entries = json.loads(running.read_text())
        for status in ({}, {"status": None}, {"status": "new word"}):
            running.write_text(json.dumps([entries[0], {**{key: value for key, value in entries[1].items() if key != "status"}, **status}]))
            for more in ((), ("--dry-run",)):
                with self.subTest(status, more=more):
                    self.assert_sends_nothing(self.start(*more), f"are at work:\n  acme-advisor, in {self.repo}\nNothing was closed", "with /exit")
            again = self.pull()
            self.assertEqual((again.returncode, again.stdout, again.stderr), (plain.returncode, plain.stdout, plain.stderr))

    def test_what_changes_there_right_before_the_message_goes_out(self):
        """It looks again then. The first look reads each screen once."""
        new = {"name": "acme-build-1", "cwd": str(self.repo), "status": "idle", "pid": 999}
        cases = {
            "one opens": (lambda: self.now_open(lambda entries: [*entries, new]), f"before the message could go out:\n  acme-build-1, in {self.repo}\n"),
            "the coordinator is replaced": (lambda: self.replaced("acme-coordinator"), f"before the message could go out:\n  acme-coordinator, in {self.repo}\n"),
            "the coordinator waits": (lambda: self.now_says("acme-coordinator", status="waiting", waitingFor="input needed"), "acme-coordinator on other-mac waits for you (input needed)"),
            "the coordinator is gone": (lambda: self.now_open(lambda entries: entries[1:]), "acme-coordinator is not open on other-mac"),
        }
        names = {"acme-coordinator": [IDLE], "acme-advisor": [IDLE], "acme-build-1": [IDLE]}
        for name, (change, shown) in cases.items():
            with self.subTest(name):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                (self.state / "rex.json").write_text(json.dumps({**names, "acme-advisor": [[change(), IDLE], IDLE]}))
                self.assert_sends_nothing(self.start(), shown)

    def test_sends_nothing_when_the_rex_session_of_that_name_does_not_hold_that_process(self):
        for name in ("acme-advisor", "acme-coordinator"):
            for front in ("other-coordinator", "a shell", ""):
                for more in ((), ("--dry-run",)):
                    with self.subTest(name, front=front, more=more):
                        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                        self.also_open(("other-coordinator", self.there / "code/other"))
                        self.in_front(**{name: [front]})
                        self.assert_sends_nothing(self.start(*more), f":\n  {name}, in {self.repo}\n", "with /exit")

    def test_closes_the_projects_coordinator_last_when_another_name_ends_the_same_way(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-data-coordinator": [IDLE]})
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.closed(), ["id-acme-data-coordinator", "id-acme-coordinator"])

    def test_closes_a_session_that_is_in_another_terminal_of_its_rex_session(self):
        self.in_front(**{"acme-advisor": ["a shell", "acme-advisor"]})
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_a_session_with_no_process_sends_nothing(self):
        for process in ({"pid": None}, {}):
            for more in ((), ("--dry-run",)):
                with self.subTest(process, more=more):
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    self.write(self.there / ".claude-addy/running.json", json.dumps([
                        {"name": "acme-coordinator", "cwd": str(self.repo), "status": "idle", "pid": 101}, {"name": "acme-advisor", "cwd": str(self.repo), **process}]))
                    self.assert_sends_nothing(self.start(*more), f"process:\n  acme-advisor, in {self.repo}\n",
                                              "For each one, close it there with /exit, or with /stop if it runs in the background. Then run wf-pull again.")

    def test_a_link_to_a_config_folder_there_does_not_make_two_of_each_session(self):
        (self.there / ".claude-second").symlink_to(self.there / ".claude-addy")
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        for name in ("acme-advisor", "acme-coordinator"):
            self.assertEqual(result.stdout.count(f"  {name}, in {self.repo}\n"), 1, result.stdout)
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_two_entries_with_one_process_are_one_session(self):
        """Such as when it went to another folder while the lists were read."""
        self.write(self.there / ".claude-second/running.json", json.dumps([{"name": "acme-advisor", "cwd": str(self.build), "status": "idle", "pid": 102}]))
        (self.there / ".claude-second/projects").mkdir()
        result = self.start("--dry-run")
        self.assertEqual((result.returncode, result.stderr, result.stdout.count("  acme-advisor, in ")), (0, "", 1), result.stdout)

    def test_null_for_the_sessions_of_rex_is_an_empty_list(self):
        self.assert_sends_nothing(self.start(FAKE_REX_NULL="1"), "Rex has none with that name", f"  acme-advisor, in {self.repo}\n")

    def test_a_session_is_closed_when_its_process_is_gone(self):
        """A screen is read for the eighth time once /exit is typed there."""
        cases = {
            "the same process under another name": (lambda: self.now_open(lambda entries: [entries[0], {**entries[1], "name": "renamed", "cwd": "/"}]), "acme-advisor did not close"),
            "another process with that name": (lambda: self.replaced("acme-advisor"), f"that the question did not name:\n  acme-advisor, in {self.repo}\nNothing was moved. Closed already: acme-advisor."),
        }
        for name, (change, shown) in cases.items():
            with self.subTest(name):
                (self.state / "rex.log").unlink(missing_ok=True)
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": [IDLE] * 7 + [[change(), IDLE], IDLE]}))
                self.assert_stopped(self.start(FAKE_STAYS_OPEN="acme-advisor", WF_PULL_CLOSE_SECONDS="0.5"), shown)
                self.assertEqual((self.closed(), self.beads()), (["id-acme-advisor"], []))

    def test_says_who_said_that_everything_is_written_down(self):
        result = self.start(answer="n\n")
        self.assertIn("acme-coordinator on other-mac says that everything is written down. These sessions are open there:\n", result.stdout)

    def test_stops_when_a_session_does_not_close(self):
        self.assert_stopped(self.start(FAKE_STAYS_OPEN="acme-advisor", WF_PULL_CLOSE_SECONDS="0.5"), "did not close", "acme-advisor")
        self.assertEqual(self.closed(), ["id-acme-advisor"])  # and leaves the coordinator open
        self.assertEqual(self.beads(), [])

    def test_a_session_it_cannot_reach_through_rex_is_left_to_the_owner(self):
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE]}))
        self.assert_stopped(self.start(), "acme-advisor", "close it there with /exit")
        self.assertEqual(self.typed(), [])

    def not_its_own(self):
        """Sessions that count as open, and are not of the project's own roles."""
        return {
            "another project's": ("acme-web-coordinator", self.there / "code/acme-web"),
            "one with its own name in the project's folder": ("review", self.repo),
            "one with the prefix in the name, but not at its start": ("my-acme-advisor", self.build),
            "one with the prefix and no dash": ("acmeadvisor", self.repo),
        }

    def test_a_session_that_is_not_of_the_projects_roles_is_left_to_the_owner(self):
        for name, session in {**self.not_its_own(), "one with no name": (None, self.repo)}.items():
            for more in ((), ("--dry-run",)):
                with self.subTest(name, more=more):
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    self.also_open(session)
                    result = self.start(*more)
                    self.assert_sends_nothing(result, f":\n  {session[0] or 'a session with no name'}, in {session[1]}\n", "wf-pull does not close", "with /exit")

    def test_such_a_session_that_opens_during_the_wait_closes_nothing(self):
        for name, session in self.not_its_own().items():
            with self.subTest(name):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                self.also_open(session, during_the_wait=True)
                self.assert_stopped(self.start(), f":\n  {session[0]}, in {session[1]}\n", "wf-pull does not close")
                self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    # Another project can be registered in a folder inside this one

    def acme_web(self, prefix="acme-web", root=None):
        """The project acme-web, in the folder web of acme, which a link names too."""
        web, profile = self.repo / "web", self.there / ".config/pdlc/acme-web"
        web.mkdir(exist_ok=True)
        self.make_profile(profile, prefix)
        self.register(self.there, (self.profile, self.repo), (profile, root or web))
        return web

    def test_a_session_of_a_project_inside_this_one_is_left_to_the_owner(self):
        web, linked = self.acme_web(), self.there / "linked"
        linked.symlink_to(web)
        cases = {
            "its coordinator": ("acme-web-coordinator", web, web),
            "this prefix, in its folder": ("acme-build-1", web, web),
            "its prefix, in this project's own folder": ("acme-web-build-1", self.repo, web),
            "its root is registered through a link": ("acme-build-1", web, linked),
        }
        for name, (session, folder, root) in cases.items():
            for more in ((), ("--dry-run",)):
                with self.subTest(name, more=more):
                    self.acme_web(root=root)
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    self.also_open((session, folder))
                    self.assert_sends_nothing(self.start(*more), f":\n  {session}, in {folder}\n", "wf-pull does not close")

    def test_a_session_of_a_project_inside_this_one_that_opens_during_the_wait_closes_nothing(self):
        web = self.acme_web()
        self.also_open(("acme-web-coordinator", web), during_the_wait=True)
        self.assert_stopped(self.start(), f":\n  acme-web-coordinator, in {web}\n", "wf-pull does not close")
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_a_broken_profile_of_a_project_inside_this_one_leaves_its_roots(self):
        web = self.acme_web()
        self.write(self.there / ".config/pdlc/acme-web/workflow.toml", "session_prefix = \n")
        self.assertEqual(self.start("--dry-run").returncode, 0)
        self.also_open(("acme-build-1", web))
        self.assert_sends_nothing(self.start(), f":\n  acme-build-1, in {web}\n", "wf-pull does not close")

    def test_a_plain_pull_offers_start_only_when_it_closes_every_open_session(self):
        web = self.acme_web()
        cases = {"only its own": ([], True), "one of a project inside this one": ([("acme-web-coordinator", web)], False), "another one": ([("review", self.repo)], False)}
        for name, (more, offered) in cases.items():
            with self.subTest(name):
                self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                self.also_open(*more)
                result = self.pull()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("close these sessions with /exit and run wf-pull again." + " Or add --start, and wf-pull does all of that." * offered + "\n", result.stderr)
        self.assertFalse((self.state / "rex.log").exists())

    def test_another_project_around_this_one_changes_nothing(self):
        """Nor does one inside it that holds a worktree of this project: the folder that is closest to the session counts."""
        inner = self.acme_web() / "fix"
        self.git(self.repo, "worktree", "add", "-q", "-b", "fix", str(inner))
        around = self.there / ".config/pdlc/all"
        self.make_profile(around, "ac")
        with (self.there / ".config/pdlc/profiles.toml").open("a") as out:
            out.write(f'[[profile]]\npath = "{around}"\nroots = ["{self.there}/code"]\n')
        self.also_open(("acme-build-1", self.build), ("acme-build-2", inner))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-build-1", "id-acme-build-2", "id-acme-coordinator"])

    def test_a_project_with_a_shorter_prefix_around_this_one_changes_nothing(self):
        """Each name of acme-web starts with acme- too."""
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text().replace('"acme"', '"acme-web"'))
        around = self.there / ".config/pdlc/all"
        self.make_profile(around, "acme")
        self.register(self.there, (self.profile, self.repo), (around, self.there / "code"))
        self.open_there(**{"acme-web-coordinator": [IDLE], "acme-web-advisor": [IDLE]})
        result = self.start("--dry-run", project="acme-web")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn(f"close:\n  acme-web-advisor, in {self.repo}\n  acme-web-coordinator, in {self.repo}\n", result.stdout)

    def test_a_name_that_is_there_twice_sends_nothing(self):
        for name, folder in (("in one folder", self.repo), ("in two", self.build)):
            for more in ((), ("--dry-run",)):
                with self.subTest(name, more=more):
                    self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})
                    self.also_open(("acme-advisor", folder))
                    shown = "more than one session with the same name on other-mac, and wf-pull closes a session by its name"
                    self.assert_sends_nothing(self.start(*more), shown, f":\n  acme-advisor, in {self.repo}\n  acme-advisor, in {folder}\n")

    def test_a_name_that_rex_has_twice_sends_nothing(self):
        for more in ((), ("--dry-run",)):
            with self.subTest(more=more):
                result = self.start(*more, FAKE_TWICE_IN_REX="acme-advisor")
                self.assert_sends_nothing(result, "Rex on other-mac has more than one session with the name", f":\n  acme-advisor, in {self.repo}\n")

    def test_a_name_that_rex_has_twice_for_others_is_no_problem(self):
        self.assertEqual(self.start("--dry-run", FAKE_TWICE_IN_REX="build build").returncode, 0)

    def test_without_a_coordinator_there_is_nobody_to_prepare(self):
        self.open_there(**{"acme-advisor": [IDLE]})
        self.assert_stopped(self.start(), "acme-coordinator is not open", "acme-advisor")
        self.assertEqual(self.typed(), [])

    def assert_sends_nothing(self, result, *shown):
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        for text in shown:
            self.assertIn(text, result.stderr)
        self.assertEqual((self.typed(), self.beads(), self.asked), ([], [], 0))

    def test_a_move_it_would_refuse_sends_nothing_and_closes_nothing(self):
        sealed = '[[protected]]\nneedle = "acme-sealed"\nmessage = "ask"\n'
        other = self.here / ".config/pdlc/acme-old"
        self.make_profile(other, "acme")
        cases = {
            "work that is only here": ("work that is only on this machine", lambda: self.write(self.new / "mine.txt", "only here\n")),
            "a link in the place": ("is a link or a file", lambda: self.link(self.new, self.here / "elsewhere")),
            "another profile": ("already belongs to another profile", lambda: self.register(self.here, (other, self.new))),
            "no such kit here": ("there is no kit called addy on this machine", lambda: self.write(self.here / "kits.conf", "main .claude\n")),
            "a session here": ("is open on this machine", lambda: self.open_session(self.here, "acme-advisor", self.new)),
            "a protected folder": ("protects a folder that the profile on other-mac does not", lambda: self.write(self.new_profile / "workflow.toml", sealed)),
            "a file where the profile has a folder": ("is not a folder on this machine", lambda: self.write(self.new_profile, "a file\n")),
            "a list that bd cannot read there": ("merge conflict in issues", lambda: self.env.update(FAKE_BD_FAILS="there list --label acme --all --limit 0 --json")),
            "a list that bd cannot read here": ("merge conflict in issues", lambda: self.env.update(FAKE_BD_FAILS="here list --all --limit 0 --json")),
            "no folder of the list here": ("code/tasks", lambda: (self.here / "code/tasks").rmdir()),
            "an issue that does not say when it changed": ("cannot read what bd prints on other-mac", lambda: self.env.update(FAKE_ISSUES='[{"id": "acme-1"}]')),
            "a place for the done file": ("cannot copy", lambda: self.write(self.profile / "workflow.toml", workflow.replace('.claude/advisor"', 'my notes"'))),
        }
        workflow = (self.profile / "workflow.toml").read_text()
        shutil.copytree(self.tmp / "Users", self.tmp / "saved", symlinks=True)
        env = dict(self.env)
        for name, (shown, prepare) in cases.items():
            with self.subTest(name):
                prepare()
                self.assert_sends_nothing(self.start(), shown)
            shutil.rmtree(self.tmp / "Users")
            shutil.copytree(self.tmp / "saved", self.tmp / "Users", symlinks=True)
            self.env = dict(env)

    def pull_once(self):
        """So that the project is here too, and the same as there."""
        self.open_there()
        self.assertEqual(self.pull().returncode, 0)
        self.open_there(**{"acme-coordinator": [IDLE], "acme-advisor": [IDLE]})

    def conversation_here(self):
        """The one that a pull brought here."""
        self.pull_once()
        return self.here / ".claude-addy/projects" / self.encoded(self.new) / f"{SESSION}.jsonl"

    def test_a_conversation_that_went_on_here_sends_nothing(self):
        """A plain pull accepts one that is only longer here, but the message makes the one there go on too."""
        here = self.conversation_here()
        with here.open("a") as out:
            out.write("went on here\n")
        self.assert_sends_nothing(self.start(), f"conversation {SESSION} is longer on this machine", f"rename {here}")
        with self.transcript.open("a") as out:
            out.write("went on there\n")
        self.assert_sends_nothing(self.start(), f"conversation {SESSION} went on in both places", f"rename {here}")
        self.assertFalse(list(self.here.rglob("*wf-pull-partial*")))

    def test_a_longer_conversation_here_is_kept_when_no_message_goes_out(self):
        here = self.conversation_here()
        with here.open("a") as out:
            out.write("went on here\n")
        self.open_there()
        self.assertEqual(self.start().returncode, 0)
        self.assertIn("went on here", here.read_text())

    # The conversation that moves is that of the coordinator it closes

    def test_a_newer_conversation_under_another_kit_sends_nothing(self):
        self.open_there(**{"acme-coordinator": [IDLE]})
        running = self.there / ".claude-addy/running.json"
        running.rename(self.there / ".claude/running.json")
        self.env["FAKE_KIT_FOLDER"] = ".claude"
        self.converse()
        for args in ((), ("--dry-run",)):
            with self.subTest(args):
                result = self.start(*args, TZ="UTC")
                self.assert_sends_nothing(result)
                self.assertEqual((result.stdout, result.stderr), ("", self.under_another_kit()))
                self.assertFalse(self.new.exists())

    def has_conversation(self, session):
        """A shell command: from then on, the coordinator there has this conversation."""
        return self.now_says("acme-coordinator", sessionId=session)

    def other_one_is_open(self, *way, done="Nothing was sent, closed or moved."):
        return (
            f"wf-pull: acme-coordinator is open on other-mac with the conversation {NEWER}, which is not the one that wf-pull would move. {done}\n"
            f"  wf-pull found under addy: {SESSION}, the conversation of acme-coordinator logged in {self.repo} on 2026-12-30 at 17:00\n"
            "To move the one that it found, quit acme-coordinator there with /exit.\n"
            + "".join(way) + "Then run wf-pull again.\n"
        )

    def resume_it(self, kit):
        return (
            "To move the open one, quit it with /exit, and start it there once more, so that it is the newest. Then quit it again:\n"
            f"  cd {self.repo} && env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit {kit} --resume {NEWER} --agent pdlc:coordinator "
            "--effort high --system-prompt-snapshot off -n acme-coordinator\n"
            + ("It is under main, not under addy, so the next run of wf-pull stops once more, and you choose which kit to go on with.\n" if kit == "main" else "")
        )

    def test_an_open_coordinator_with_another_conversation_sends_nothing(self):
        self.run_there(self.has_conversation(NEWER))
        for kit, config in (("main", ".claude"), ("addy", ".claude-addy"), ("again", ".claude-addy"), (None, None)):
            if kit == "again":  # another name for the folder of the project's own kit
                self.write(self.there / "kits.conf", "again .claude-addy\nmain .claude\naddy .claude-addy\n")
            saved = self.converse(time="2026-12-28T10:00:00-0700", config=config) if kit else None
            for args in ((), ("--dry-run",)):
                with self.subTest(kit=kit, args=args):
                    result = self.start(*args, TZ="UTC")
                    self.assert_sends_nothing(result)
                    self.assertEqual((result.stdout, result.stderr), ("", self.other_one_is_open(*([self.resume_it(kit)] if kit else []))))
                    self.assertFalse(self.new.exists())
            if saved:
                saved.unlink()

    def test_an_open_coordinator_whose_conversation_was_not_found_sends_nothing(self):
        self.log.unlink()
        self.run_there(self.has_conversation(SESSION))
        self.assert_sends_nothing(self.start(), f"with the conversation {SESSION}", "  wf-pull found under addy: no conversation\n", "To start fresh here, quit")

    def test_moves_the_conversation_of_the_open_coordinator(self):
        self.run_there(self.has_conversation(SESSION))
        self.converse(time="2026-12-28T10:00:00-0700")
        self.assertEqual(self.start("--dry-run").returncode, 0)
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])
        self.assertEqual([path.name for path in self.here.rglob("*.jsonl")], [f"{SESSION}.jsonl"])

    def test_moves_when_claude_code_gives_no_id_of_the_conversation(self):
        for says in ({}, {"sessionId": None}):
            with self.subTest(says):
                self.run_there(self.now_says("acme-coordinator", **says))
                result = self.start("--dry-run")
                self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual([path.name for path in self.here.rglob("*.jsonl")], [f"{SESSION}.jsonl"])

    def test_the_conversation_of_another_role_does_not_matter(self):
        self.run_there(self.now_says("acme-advisor", sessionId=NEWER))
        self.assertEqual(self.start("--dry-run").returncode, 0)

    def test_two_sessions_with_one_name_and_no_process_are_named_once(self):
        """As before wf-pull read the id of their conversations."""
        entry = {"name": "acme-build-1", "cwd": str(self.repo), "kind": "background", "state": "working"}
        self.write(self.there / ".claude-addy/running.json", json.dumps([{**entry, "sessionId": session} for session in (SESSION, NEWER)]))
        result = self.start("--dry-run")
        self.assert_sends_nothing(result, "does not say that these sessions have a process")
        self.assertEqual(result.stderr.count("acme-build-1, in"), 1)

    def test_a_newer_conversation_that_begins_during_the_wait_closes_nothing(self):
        """Under another kit, and in the project's own when the coordinator that is open has the older one."""
        self.run_there(self.has_conversation(SESSION))
        self.prepares(self.begins_later(self.converse) + "\n")
        result = self.start(TZ="UTC")
        self.assert_stopped(result)
        self.assertEqual(result.stderr, self.under_another_kit())
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))
        shutil.rmtree(self.there / ".claude")
        self.write(self.tmp / "entry", self.entry(NEWER, "2026-12-31T10:00:00-0700"))
        self.prepares(f"echo newer > {self.transcript.with_name(NEWER)}.jsonl; cat {self.tmp}/entry >> {self.log}\n")
        result = self.start(TZ="UTC")
        self.assert_stopped(result, f"with the conversation {SESSION}", f"found under addy: {NEWER}", "would move. Nothing was closed or moved.\n")
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_says_what_is_closed_when_a_newer_conversation_begins_after_the_question(self):
        result = self.start(earlier=[(QUESTION, self.converse)], TZ="UTC")
        self.assert_stopped(result, self.under_another_kit(done="Nothing was moved. Closed already: acme-advisor, acme-coordinator."))
        self.assertNotIn("Copying", result.stdout)

    def test_says_what_is_closed_when_a_newer_conversation_begins_during_the_copy(self):
        begins = self.begins_later(self.converse)
        self.after_rsync(f'case "$*" in */acme-build-logo/*) {begins};; esac')
        result = self.start(TZ="UTC")
        self.assert_stopped(result, self.under_another_kit(done="Nothing was moved. Closed already: acme-advisor, acme-coordinator."))

    def test_gives_the_command_that_wf_start_gives(self):
        self.converse()
        self.log.unlink()
        printed = subprocess.run([sys.executable, str(REPO / "bin/wf-start"), "acme", "--resume"],
                                 env={**self.env, "HOME": str(self.there)}, capture_output=True, text=True).stderr
        command, = [line for line in printed.splitlines() if "claude-kit move" in line]
        self.assertIn(f"\n{command}\n", self.start().stderr)

    def test_a_session_that_rex_cannot_read_sends_nothing(self):
        (self.state / "rex.json").write_text(json.dumps({"acme-coordinator": [IDLE], "acme-advisor": []}))
        self.assert_sends_nothing(self.start(), "on other-mac: ", "rex capture failed for acme-advisor")

    def test_the_checks_before_the_message_leave_no_copy(self):
        result = self.start(answer="n\n")
        self.assert_stopped(result, "Nothing was closed")
        self.assertNotIn("What was copied so far", result.stderr)
        self.assertFalse(list(self.here.rglob("*wf-pull-partial*")))

    def test_checks_the_profile_again_after_the_coordinator_wrote_everything_down(self):
        self.write(self.new_profile / "private", "a file\n")
        self.prepares(f"mkdir {self.profile}/private; echo x > {self.profile}/private/x\n")
        result = self.start()
        self.assert_stopped(result, f"{self.new_profile}/private is a file on this machine")
        self.assertEqual(result.stderr.count(f"{self.new_profile}.wf-pull-partial"), 1, result.stderr)

    def test_needs_a_terminal_only_when_it_has_to_ask(self):
        for open_now in ({"acme-coordinator": [IDLE]}, {}):
            with self.subTest(open_now):
                self.open_there(**open_now)
                result = self.pull("acme", "--from", "other-mac", "--start")
                self.assert_stopped(result, "needs a terminal")
                self.assertEqual((self.typed(), self.beads()), ([], []))

    def test_stops_when_the_task_list_does_not_sync(self):
        for step in ("there dolt pull", "there dolt push", "here dolt pull"):
            with self.subTest(step):
                self.open_there()
                (self.state / "bd.log").unlink(missing_ok=True)
                self.assert_stopped(self.start(FAKE_BD_FAILS=step), "merge conflict in issues", "Run wf-pull again")
                self.assertEqual(self.beads()[-1], step)

    def issue(self, number, time="2026-12-30T10:00:00Z", **more):
        return {"id": f"acme-{number}", "updated_at": time, **more}

    def test_stops_when_the_task_list_here_is_not_up_to_date_after_the_sync(self):
        """bd exits 0 when it did not sync, and only says so."""
        there = json.dumps([self.issue(1), self.issue(2, status="closed"), self.issue(3, labels=["acme"])])
        cases = {
            "missing": ([self.issue(1), self.issue(3)], "acme-2, which is missing here"),
            "older": ([self.issue(1, "2026-12-30T09:59:59.9Z"), self.issue(2), self.issue(3)], "acme-1, which is older here"),
        }
        for name, (here, shown) in cases.items():
            with self.subTest(name):
                self.open_there()
                result = self.start(FAKE_BD_NOTICE="No remote is configured", FAKE_ISSUES=there, FAKE_ISSUES_HERE=json.dumps(here))
                self.assert_stopped(result, f"\n  {shown}\n", "nothing was copied")
                self.assertEqual(result.stderr.count(" here\n"), 1, result.stderr)
                self.assertNotIn("Copying", result.stdout)

    def test_shows_what_bd_prints_for_the_sync(self):
        """A new label there does not change updated_at, so the compare does not see that it did not arrive."""
        self.open_there()
        skips, pulled = "skipping push: rig is local-only (no-push: true)", "Pull complete.\n  Warning: pull was slow"
        here, there = json.dumps([self.issue(1, labels=["acme"])]), json.dumps([self.issue(1, labels=["acme", "human"])])
        result = self.start(FAKE_BD_NOTICE=skips, FAKE_BD_SKIPS="push", FAKE_ISSUES=there, FAKE_ISSUES_HERE=here)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertIn(f"`bd dolt pull` on other-mac printed:\n  {pulled}\n`bd dolt push` on other-mac printed:\n  {skips}\n"
                      f"`bd dolt pull` on this machine printed:\n  {pulled}\nCopying", result.stdout)

    def test_finds_an_issue_under_each_name_of_the_project_that_did_not_arrive(self):
        """The name of the repo's folder and that of the profile's folder count too."""
        profile = self.profile.with_name("acme-rules")
        self.profile.rename(profile)
        self.register(self.there, (profile, self.repo))
        there = [self.issue(1), self.issue(2, labels=["acme-rules"]), self.issue(3, labels=["recipes"])]
        self.open_there()
        result = self.start(FAKE_BD_NOTICE="skipping push", FAKE_ISSUES=json.dumps(there), FAKE_ISSUES_HERE=json.dumps([self.issue(1)]))
        self.assert_stopped(result, "\n  acme-2, which is missing here\n")
        self.assertNotIn("acme-3", result.stderr)

    def test_a_task_list_here_that_is_newer_is_no_problem(self):
        """Such as an issue that lost its label here, or a time that is written for another time zone."""
        here = [self.issue(1, "2026-12-30T10:00:01Z", labels=[]), self.issue(2, "2026-12-30T05:00:00-05:00"), self.issue(3)]
        self.open_there()
        result = self.start(FAKE_BD_NOTICE="No remote is configured", FAKE_ISSUES=json.dumps([self.issue(1), self.issue(2)]), FAKE_ISSUES_HERE=json.dumps(here))
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])

    def test_a_task_list_with_no_remote_sends_nothing(self):
        for where, name in (("THERE", "on other-mac"), ("HERE", "on this machine")):
            for remotes in ("[]", "null"):
                for more in ((), ("--dry-run",)):
                    with self.subTest(where, remotes=remotes, more=more):
                        result = self.start(*more, **{f"FAKE_REMOTES_{where}": remotes})
                        self.assert_sends_nothing(result, f"the beads task list {name} has no remote", "without --start")

    def test_a_list_that_is_not_synced_needs_no_remote(self):
        self.open_there()
        result = self.start(FAKE_ISSUES="[]", FAKE_REMOTES_THERE="[]", FAKE_REMOTES_HERE="[]", FAKE_BD_FAILS="here list --all --limit 0 --json")
        self.assertEqual((result.returncode, self.beads()), (0, []), result.stderr)

    def test_stops_when_beads_prints_something_else(self):
        self.open_there()
        for printed in ("No issues", '{"data": []}'):
            with self.subTest(printed):
                self.assert_stopped(self.start(FAKE_ISSUES=printed), "cannot read what bd prints on other-mac", "nothing was moved")

    def test_stops_when_inbox_toml_there_cannot_be_read(self):
        self.open_there()
        self.write(self.there / ".config/pdlc/inbox.toml", "tasks = \n")
        self.assert_stopped(self.start(), "other-mac:~/.config/pdlc/inbox.toml cannot be read")

    def test_leaves_the_task_list_alone_when_it_has_no_issue_of_the_project(self):
        self.open_there()
        self.assertEqual(self.start(FAKE_ISSUES="[]").returncode, 0)
        self.assertEqual(self.beads(), [])
        self.assertIn("there list --label acme --all --limit 0 --json", (self.state / "bd.log").read_text())

    def test_no_task_list_on_a_machine_is_no_problem(self):
        for home in (self.there, self.here):
            with self.subTest(home.name):
                (home / ".config/pdlc/inbox.toml").rename(home / "inbox.kept")
                self.open_there()
                result = self.start("--dry-run")
                self.assertEqual((result.returncode, self.beads()), (0, []), result.stderr)
                (home / "inbox.kept").rename(home / ".config/pdlc/inbox.toml")

    def test_a_dry_run_says_what_it_would_do_and_does_none_of_it(self):
        result = self.start("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("acme-advisor", "acme-coordinator", "task list", "Would copy"):
            self.assertIn(text, result.stdout)
        self.assertEqual((self.typed(), self.beads(), self.typed("here"), self.asked), ([], [], [], 0))
        self.assertFalse(self.new.exists())

    # A yes closes every session, and the owner closes those of the other messages by hand. So each one is named, however many there are

    def assert_names_all(self, text, names, folder):
        for name in names:
            self.assertEqual(text.count(f"\n  {name}, in {folder}\n"), 1, text)

    def test_names_every_session_that_the_yes_closes(self):
        names = ["acme-coordinator", "acme-advisor", *(f"acme-build-{n}" for n in range(11))]
        self.open_there(**{name: [IDLE] for name in names})
        for more in (("--dry-run",), ()):
            with self.subTest(more=more):
                self.assert_names_all(self.start(*more, answer="n\n").stdout, names, self.repo)
        self.assertEqual(self.asked, 1)
        plain = self.pull()
        self.assertEqual((plain.returncode, plain.stderr.count(f", in {self.repo}\n"), plain.stderr.count("  and 3 more\n")), (1, 10, 1), plain.stderr)

    def test_names_every_session_that_the_owner_has_to_close(self):
        own, others = [f"acme-build-{n}" for n in range(12)], [f"review-{n}" for n in range(12)]
        cases = {
            "not of its own roles": (others, lambda: None, {}, "wf-pull does not close"),
            "no coordinator": (own, lambda: None, {}, "acme-coordinator is not open"),
            "not in Rex": (own, lambda: None, {"FAKE_REX_NULL": "1"}, "Rex has none with that name"),
            "another one in front": (own, lambda: self.in_front(**{name: ["a shell"] for name in own}), {}, "in front"),
        }
        for name, (names, prepare, env, shown) in cases.items():
            with self.subTest(name):
                self.open_there(**{name: [IDLE] for name in names})
                prepare()
                result = self.start(**env)
                self.assert_sends_nothing(result, shown)
                self.assert_names_all(result.stderr + "\n", names, self.repo)

    def test_names_every_session_that_is_open_here_or_opens_there_during_the_copy(self):
        names = [f"acme-build-{n}" for n in range(12)]
        self.write(self.state / "many", json.dumps([{"name": name, "cwd": "/"} for name in names]))
        self.after_rsync(f'case "$*" in */code/acme/*) cp {self.state}/many {self.there}/.claude-addy/running.json;; esac')
        result = self.start()
        self.assert_stopped(result, "acme is still open on other-mac")
        self.assert_names_all(result.stderr, names, "/")
        shutil.copy(self.state / "many", self.here / ".claude-addy/running.json")
        result = self.start()
        self.assert_stopped(result, "acme is open on this machine")
        self.assert_names_all(result.stderr, names, "/")

    def test_does_not_start_a_project_that_wf_check_finds_wrong(self):
        self.open_there()
        (self.here / ".claude/settings.json").unlink()
        result = self.start()
        self.assertEqual(result.returncode, 1)
        self.assertIn("wf-check found a problem", result.stdout)
        self.assertEqual(self.typed("here"), [])

    # A note here that was the same there until the message made the coordinator there update it

    def assert_work_here_stops_it(self, result, *names):
        """It names these files and no other work. They come in the order of the file system, which is not the same on each computer."""
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(" has work that is only on this machine:\n", result.stderr)
        shown = result.stderr.split(" has work that is only on this machine:\n")[1].split("\nNo project was changed.")[0].splitlines()
        self.assertEqual(sorted(shown), sorted(f"  the file ./{name}" for name in names))
        self.assertFalse(list(self.here.rglob("*before-pull*")))
        self.assertEqual(self.typed("here"), [])

    def test_an_unchanged_older_note_here_does_not_stop_the_move(self):
        self.pull_once()
        notes, names = ".claude/advisor", ("handoff.md", "carry-forward.md", "rulings.md")
        before = {name: (self.new / notes / name).read_text() for name in names}
        self.prepares("".join(f"echo prepared >> {self.repo}/{notes}/{name}\n" for name in names))
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        for name in names:
            self.assertEqual((self.new / notes / name).read_text(), before[name] + "prepared\n")
            self.assertEqual((self.here / "code/acme.before-pull" / notes / name).read_text(), before[name])

    def test_a_note_that_changes_here_during_the_wait_closes_nothing(self):
        self.pull_once()
        self.prepares(f"echo prepared >> {self.repo}/.claude/advisor/handoff.md; echo mine >> {self.new}/.claude/advisor/handoff.md\n")
        result = self.start()
        self.assert_work_here_stops_it(result, ".claude/advisor/handoff.md")
        self.assertIn("Nothing was closed", result.stderr)
        self.assertEqual(result.stderr.count("ompare the two before you copy it"), 1, result.stderr)
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_a_note_that_changes_here_during_the_copy_puts_nothing_in_place(self):
        self.pull_once()
        self.prepares(f"echo prepared >> {self.repo}/.claude/advisor/handoff.md\n")
        self.after_rsync(f'case "$*" in */code/acme/*) echo mine >> {self.new}/.claude/advisor/handoff.md;; esac')
        result = self.start()
        self.assert_work_here_stops_it(result, ".claude/advisor/handoff.md")
        self.assertIn("(handoff.md), so compare the two before you copy it", result.stderr)
        self.assertTrue((self.new / ".claude/advisor/handoff.md").read_text().endswith("mine\n"))

    def test_a_note_that_was_not_the_same_before_the_message_sends_nothing(self):
        self.pull_once()
        self.write(self.repo / ".claude/advisor/handoff.md", "newer\n")
        result = self.start()
        self.assert_work_here_stops_it(result, ".claude/advisor/handoff.md")
        self.assert_sends_nothing(result)

    def test_a_file_that_is_no_note_closes_nothing(self):
        others = ".claude/advisor/tasks.md", ".claude/advisor/reports/handoff.md", "plans/handoff.md"
        for name in others:
            self.write(self.repo / name, "first\n")
        self.pull_once()
        for name in others:
            with self.subTest(name):
                self.write(self.repo / name, "first\n")
                self.prepares(f"echo later >> {self.repo}/{name}\n")
                result = self.start()
                self.assert_work_here_stops_it(result, name)
                self.assertIn("Nothing was closed", result.stderr)
                self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))
            self.write(self.repo / name, "first\n")

    def test_an_older_note_stops_it_when_no_message_goes_out(self):
        """Only the message makes sure that the one there is the newer one."""
        self.pull_once()
        self.write(self.repo / ".claude/advisor/handoff.md", "newer\n")
        self.open_there()
        for start in (self.pull, self.start):
            with self.subTest(start.__name__):
                result = start()
                self.assert_work_here_stops_it(result, ".claude/advisor/handoff.md")
                self.assertEqual((self.typed(), self.beads()), ([], []))
                self.assertIn("other-mac. A note here can be older than the one there (handoff.md), so compare the two before you copy it. If you", result.stderr)

    def test_says_to_compare_an_older_note_that_the_list_does_not_show(self):
        self.pull_once()
        for name in ("rulings.md", "handoff.md"):
            self.write(self.repo / ".claude/advisor" / name, "newer\n")
        for number in range(11):  # a tag comes before a file in the list
            self.git(self.new, "tag", f"only-here-{number}", self.git(self.new, "commit-tree", "HEAD^{tree}", "-m", f"{number}"))
        self.open_there()
        result = self.pull()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("advisor/rulings.md", result.stderr)
        self.assertIn("  and 3 more\n", result.stderr)
        self.assertIn("(handoff.md, rulings.md), so compare the two before you copy it", result.stderr)

    def test_says_nothing_of_an_older_note_for_another_file(self):
        others = ".claude/advisor/tasks.md", ".claude/advisor/reports/handoff.md", "plans/handoff.md"
        for name in others:
            self.write(self.repo / name, "first\n")
        self.pull_once()
        for name in others:
            self.write(self.new / name, f"only here, in {name}\n")
        self.open_there()
        result = self.pull()
        self.assert_work_here_stops_it(result, *others)
        self.assertNotIn("ompare the two", result.stderr)

    def test_a_note_that_changes_there_later_stops_it_when_no_message_went_out(self):
        """It was the same when wf-pull first looked. The profile is copied twice: for the checks, and for the move."""
        self.pull_once()
        self.open_there()
        self.after_rsync(f'case "$*" in *{self.profile}/*) [ ! -e {self.tmp}/once ] || echo later >> {self.repo}/.claude/advisor/handoff.md; touch {self.tmp}/once;; esac')
        self.assert_work_here_stops_it(self.start(), ".claude/advisor/handoff.md")

    def test_a_note_that_changed_here_after_the_message_is_not_old_later_either(self):
        """It is the same as the one there when wf-pull looks before the question, and then the one there changes once more."""
        self.pull_once()
        self.prepares("".join(f"echo both >> {repo}/.claude/advisor/handoff.md\n" for repo in (self.repo, self.new)))
        self.after_rsync(f'case "$*" in *{self.profile}/*) [ ! -e {self.tmp}/once ] || echo later >> {self.repo}/.claude/advisor/handoff.md; touch {self.tmp}/once;; esac')
        self.assert_work_here_stops_it(self.start(), ".claude/advisor/handoff.md")

    def test_a_new_worktree_there_whose_place_here_has_work_closes_nothing(self):
        self.write(self.here / "code/acme-added/mine.txt", "only here\n")
        self.prepares(f"git -C {self.repo} worktree add -q -b added {self.there}/code/acme-added\n")
        result = self.start()
        self.assert_work_here_stops_it(result, "mine.txt")
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    def test_a_session_that_opens_here_during_the_wait_closes_nothing(self):
        self.write(self.state / "opens", json.dumps([{"name": "acme-advisor", "cwd": "/"}]))
        self.prepares(f"cp {self.state}/opens {self.here}/.claude-addy/running.json\n")
        self.assert_stopped(self.start(), "acme is open on this machine")
        self.assertEqual((self.closed(), self.beads(), self.asked), ([], [], 0))

    # What the move itself does now, with --start

    def test_never_closes_the_sessions_of_this_computer(self):
        self.env["OTHER_HOME"] = str(self.here)
        self.write(self.here / ".config/pdlc/profiles.toml", (self.there / ".config/pdlc/profiles.toml").read_text())
        self.assert_stopped(self.start(), "other-mac is this machine")
        self.assertEqual(self.typed(), [])

    def test_finds_a_session_in_a_worktree_outside_the_home_folder(self):
        scratch = self.tmp / "scratch"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(scratch))
        for name, shown in (("acme-build-1", "acme-coordinator is not open"), ("evals-build", "wf-pull does not close")):
            with self.subTest(name):
                self.open_there()
                self.also_open((name, scratch))
                self.assert_sends_nothing(self.start(), shown, f"{name}, in {scratch}")
        self.open_there(**{"acme-coordinator": [IDLE]})
        self.also_open(("acme-build-1", scratch))
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.closed(), ["id-acme-build-1", "id-acme-coordinator"])

    def test_finds_the_sessions_when_the_kit_has_another_folder_there(self):
        self.move_kit(self.there, ".kits/addy")
        self.env["FAKE_KIT_FOLDER"] = ".kits/addy"
        self.assert_stopped(self.start(answer="n\n"), "acme-coordinator, in", "acme-advisor, in", "Close them")
        self.assertEqual(self.closed(), [])
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.closed(), ["id-acme-advisor", "id-acme-coordinator"])

    def test_looks_up_the_project_again_after_the_coordinator_changed_its_worktrees(self):
        gone, added, outside = self.there / "code/acme-old", self.there / "code/acme-added", self.tmp / "scratch"
        for tree in (gone, outside):
            self.git(self.repo, "worktree", "add", "-q", "--detach", str(tree))
        self.register(self.there, (self.profile, self.repo, self.there / "code/acme-gone"))
        self.git(self.repo, "init", "-q", ".venv/src/tool")
        registry = self.there / ".config/pdlc/profiles.toml"
        self.write(self.tmp / "registry", registry.read_text().replace(f'"{self.profile}"', f'"{self.profile}-2"'))
        self.prepares(f"git -C {self.repo} worktree remove {gone}\ngit -C {self.repo} worktree add -q -b added {added}\n"
                      f"echo later > {added}/new.txt\necho changed > {outside}/app.py\n"
                      f"mv {self.profile} {self.profile}-2; cp {self.tmp}/registry {registry}\n")
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout[-1500:])
        self.assertEqual((self.here / "code/acme-added/new.txt").read_text(), "later\n")
        self.assertFalse((self.here / "code/acme-old").exists())
        self.assertNotIn("acme-old", result.stdout)
        self.assertTrue((self.here / ".config/pdlc/acme-2/workflow.toml").exists())
        # The worktree outside got its changes during the wait, so what the first look said of it was not all.
        for named in (f"the worktree {outside}, which is outside the home folder.\n",
                      f"the worktree {outside}, which is outside the home folder, and has changes that are not committed.\n", f"Passed over {self.there}/code/acme-gone", f"{self.repo}/.venv/src/tool"):
            self.assertEqual(result.stdout.count(named), 1, result.stdout)

    def assert_in_place(self, result, *shown):
        """The project is here, and it says how to start it. A second move would only move it again."""
        self.assertEqual(result.returncode, 1, result.stdout)
        for text in ("acme is in place on this machine", "Start it with:\n  wf-start acme --resume\n", *shown):
            self.assertIn(text, result.stderr)
        self.assertNotIn("un wf-pull again", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(str(self.new_profile), (self.here / ".config/pdlc/profiles.toml").read_text())
        self.assertEqual(self.typed("here"), [])

    def test_a_session_in_a_worktree_that_was_removed_is_still_open(self):
        """It has the project's prefix, and its folder was one of the project's when wf-pull first looked."""
        gone = self.there / "code/acme-old"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(gone))
        self.open_there(**{"acme-coordinator": [IDLE]})
        self.also_open(("acme-build-1", gone))
        self.prepares(f"git -C {self.repo} worktree remove {gone}\n")
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.closed(), ["id-acme-build-1", "id-acme-coordinator"])

    def test_another_session_in_a_worktree_that_was_removed_closes_nothing(self):
        """Only the folder says that it changes the project."""
        gone = self.there / "code/acme-old"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(gone))
        self.also_open(("evals-build", gone), during_the_wait=True)
        with (self.state / "prepares.sh").open("a") as out:
            out.write(f"git -C {self.repo} worktree remove {gone}\n")
        self.assert_stopped(self.start(), f"evals-build, in {gone}", "wf-pull does not close")
        self.assertEqual((self.closed(), self.asked), ([], 0))

    def test_says_that_the_project_is_in_place_when_wf_start_fails(self):
        self.open_there()
        self.assert_in_place(self.start(FAKE_NEW_FAILS="1"), "no room for a new session", "wf-start did not start it")

    def test_starts_nothing_after_a_signal(self):
        """It comes while wf-pull says that the project is here, after its last step."""
        self.open_there()
        self.write(self.tmp / "hook/sitecustomize.py", """\
import os, signal, sys
if sys.orig_argv[1].endswith("wf-pull"):
    write = sys.stdout.write
    def call(text):
        if "every file matches" in text:
            os.kill(os.getpid(), signal.SIGTERM)
        return write(text)
    sys.stdout.write = call
""")
        self.assert_in_place(self.start(PYTHONPATH=str(self.tmp / "hook")), "wf-pull was stopped before it started it")


# The moves themselves are tested in test_wf_pull.
for name in [name for name in dir(Moving) if name.startswith("test_")]:
    setattr(StartTest, name, None)
del Moving

if __name__ == "__main__":
    unittest.main()
