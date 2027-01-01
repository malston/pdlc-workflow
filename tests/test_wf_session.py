"""Tests for bin/wf-session, with a fake rex on PATH that records its arguments.

The real rex needs the Rex app, so the fake serves a session list and a screen
from files and logs every call. It also serves the session's blocks, and what
each one runs, in the shapes Rex 1.0.1 prints. PATH is the fake's folder plus /usr/bin:/bin,
so on macOS the script runs under the system bash 3.2.
"""

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from shell_terminal import ASKS, ShellTerminal  # noqa: E402

WF_SESSION = REPO / "bin" / "wf-session"

FAKE_REX = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
with open(os.environ["FAKE_REX_LOG"], "a") as log:
    log.write(json.dumps([time.time(), *sys.argv[1:]]) + "\\n")
def block_named():  # the block -b names, else the focused one, as Rex chooses it
    blocks = json.loads(Path(os.environ["FAKE_REX_BLOCKS"]).read_text())
    if "-b" in sys.argv:
        return next((b for b in blocks if b["block_id"] == sys.argv[sys.argv.index("-b") + 1]), {{}})
    return next((b for b in blocks if b.get("focused")), blocks[0])
if sys.argv[1:3] == ["session", "ls"]:
    print(Path(os.environ["FAKE_REX_SESSIONS"]).read_text())
elif sys.argv[1:3] == ["block", "ls"]:
    text = Path(os.environ["FAKE_REX_BLOCKS"]).read_text()
    if text.startswith("["):  # else a test's own text, printed as it is
        private = ("process", "screen", "focused")
        text = json.dumps({{"blocks": [{{k: v for k, v in b.items() if k not in private}} for b in json.loads(text)]}})
    print(text)
    sys.exit(int(os.environ.get("FAKE_REX_BLOCK_LS_EXIT", "0")))
elif sys.argv[1:3] == ["block", "call"]:
    process = block_named().get("process") if "-s" in sys.argv and sys.argv[-1] == "process" else None
    calls = [json.loads(line)[1:] for line in Path(os.environ["FAKE_REX_LOG"]).read_text().splitlines()]
    if process is None or str(sum(call[:2] == ["block", "call"] for call in calls)) in os.environ.get("FAKE_REX_NO_READING_AT", "").split():
        print("Error: block target not found", file=sys.stderr)
        sys.exit(3)
    print(process if isinstance(process, str) else json.dumps(process))
elif sys.argv[1] == "capture":
    if "-b" in sys.argv and sys.argv[sys.argv.index("-b") + 1] == "BAD":
        sys.exit("Error: block BAD not found")
    if "screen" in block_named():
        sys.stdout.write(block_named()["screen"])
        sys.exit()
    screens = sorted(Path(os.environ["FAKE_REX_SCREENS"]).iterdir())
    count = Path(os.environ["FAKE_REX_COUNT"])
    n = int(count.read_text()) if count.exists() else 0
    count.write_text(str(n + 1))
    if os.environ.get("FAKE_REX_FAIL_AT") == str(n + 1):
        sys.exit("Error: session not found")
    if os.environ.get("FAKE_REX_DONE_AT") == str(n + 1):  # the session writes its done file
        Path(os.environ["FAKE_REX_DONE_FILE"]).write_text("PR 7 is open\\n")
    sys.stdout.write(screens[min(n, len(screens) - 1)].read_text(encoding="utf-8"))
"""

TERMINAL = "com.superlogical.terminal.shell"
CLAUDE = {"name": "claude", "argv0": "claude"}
ZSH = {"name": "zsh", "path": "/bin/zsh", "argv0": "-zsh"}


def block(name, foreground, **more):
    """A terminal block for the fake rex. `child` is there as a trap: it is login for most real blocks."""
    process = {"child": {"name": "login", "path": "/usr/bin/login"}, "foreground": foreground}
    return {"block_id": f"block:{name}", "label": "shell", "flavor": TERMINAL, "placement": "placed", "window_id": f"window:{name}", "process": process, **more}


FILES = {"block_id": "block:files", "label": "files", "flavor": "com.superlogical.filesystem", "placement": "placed", "window_id": "window:files"}
# What every call names in the usual test session, which has one block.
ONLY = ["-b", "block:only"]

IDLE = "line 1\n\nline 2\n  \nline 3\n> \n\n  ? for shortcuts\n \n"
BUSY = "line 1\nline 2\n* Working... (esc to interrupt)\n"
# A prompt that opened while the input box held text: its usual last line is gone.
OVER_A_DRAFT = " Do you want to proceed?\n   1. Yes\n   2. No\n\n  Send or clear your message to answer \u00b7 ctrl+s to stash\n\u2500\u2500\u2500 build \u2500\n\u276f ok\n\u2500\u2500\u2500\n  \u23f5\u23f5 auto mode on (shift+tab to cycle)\n"
# Prompts from Claude Code 2.1.358. The closing words, which are what send looks for, are
# real in each one; some answers above them are shortened.
PROMPTS = {
    "merge": " Do you want to proceed?\n \u276f 1. Yes\n   2. No\n tab to amend \u00b7 ctrl+x r to report unwanted prompt \u00b7 esc to cancel\n\n",
    "edit": " Do you want to make this edit to a.txt?\n \u276f 1. Yes\n   3. No\n tab to amend \u00b7 ctrl+x r to report unwanted prompt \u00b7 esc to cancel\n\u2500\u2500\u2500 build \u2500\n",
    "question": "  Do you prefer red or blue?\n  \u276f 1. Red\n       You prefer red.\n    2. Blue\n       You prefer blue.\n    3. Type something else\n  \u2191/\u2193 to navigate \u00b7 enter to select \u00b7 esc to cancel\n\u2500\u2500\u2500 build \u2500\n",
    "plan": "   Would you like to proceed?\n   \u276f 1. Yes, and use auto mode\n     2. Yes, manually approve edits\n     3. Tell Claude what to change\n        shift+tab to approve with this feedback\n   ctrl+g to edit in Vim \u00b7 a-plan.md \u00b7 esc to cancel\n\u2500\u2500\u2500 build \u2500\n",
    "trust": " Trust this folder?\n \u276f No, exit\n   Yes, I trust this folder\n enter to confirm \u00b7 esc to cancel\n",
    "capital letter": " Do you want to proceed?\n   2. No\n Esc to cancel\n",
    "new MCP server": "    Use this MCP server\n    Use this and all future MCP servers in this project\n  \u276f Continue without using this MCP server\n  enter to confirm \u00b7 esc to reject\n",
    "new MCP servers": " \u276f [ ] one\n   [ ] two\n space to select \u00b7 esc to reject all\n",
    "eight lines up": " tab to amend \u00b7 esc to cancel\n" + "".join(f" row {n}\n" for n in range(7)),
    "typed text in the box": OVER_A_DRAFT,
    "narrow pane": " \u276f 1. Yes\n   2. No\n tab to amend \u00b7 ctrl+x r to report\n unwanted prompt \u00b7 esc to\n cancel\n",
}


class WfSessionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "rex").write_text(FAKE_REX)
        (bin_dir / "rex").chmod(0o755)
        self.log = self.tmp / "rex.log"
        self.sessions = self.tmp / "sessions.json"
        self.sessions.write_text(json.dumps({"sessions": [{"label": "advisor", "session_id": "S1"}, {"label": "build", "session_id": "S2"}]}))
        self.screens = self.tmp / "screens"
        self.screens.mkdir()
        self.set_screens(IDLE)
        self.blocks = self.tmp / "blocks.json"
        self.set_blocks(block("only", CLAUDE))
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "FAKE_REX_LOG": str(self.log),
            "FAKE_REX_SESSIONS": str(self.sessions),
            "FAKE_REX_SCREENS": str(self.screens),
            "FAKE_REX_BLOCKS": str(self.blocks),
            "FAKE_REX_COUNT": str(self.tmp / "count"),
            "PDLC_PROMPT_SECONDS": "0.01",  # these blocks have no shell to wait for; a test about the wait sets its own
        }

    def set_screens(self, *screens):
        """The screens capture serves in turn; the last one repeats."""
        for old in self.screens.iterdir():
            old.unlink()
        for number, text in enumerate(screens):
            (self.screens / f"{number:03}.txt").write_text(text, encoding="utf-8")

    def set_blocks(self, *blocks):
        self.blocks.write_text(json.dumps(blocks))

    def run_session(self, *args, timeout=60):
        return subprocess.run(
            [str(WF_SESSION), *args], capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=timeout
        )

    def rex_calls(self, times=False):
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return calls if times else [call[1:] for call in calls]

    def calls_except_ls(self):
        """The calls that read a screen or type, without the ones that look up the session and its block."""
        return [call for call in self.rex_calls() if call[0] != "block" and call[:2] != ["session", "ls"]]

    def block_calls(self):
        return [call for call in self.rex_calls() if call[0] == "block"]

    def assert_usage_error(self, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("wf-session wait LABEL", result.stdout + result.stderr)


class HelpTest(WfSessionTest):
    def test_help_lists_the_five_commands_and_the_block_option(self):
        for flag in ("-h", "--help", "help"):
            with self.subTest(flag=flag):
                result = self.run_session(flag)
                self.assertEqual(result.returncode, 0)
                for word in ("wait LABEL", "wait-for LABEL FILE", "tail LABEL", "send LABEL", "busy LABEL", "-b BLOCK", "REX_BLOCK"):
                    self.assertIn(word, result.stdout)
        self.assertEqual(self.rex_calls(), [])

    def test_no_arguments_prints_the_help(self):
        result = self.run_session()
        self.assertEqual(result.returncode, 0)
        self.assertIn("wf-session", result.stdout)

    def test_an_unknown_command_is_an_error(self):
        result = self.run_session("peek", "advisor")
        self.assert_usage_error(result)
        self.assertIn("unknown command peek", result.stderr)

    def test_each_command_needs_a_label(self):
        for command in ("wait", "wait-for", "tail", "send", "busy"):
            with self.subTest(command=command):
                self.assert_usage_error(self.run_session(command))
                self.assert_usage_error(self.run_session("-b", "B1", command))
                self.assert_usage_error(self.run_session(command, "", *(["hi"] if command in ("send", "wait-for") else [])))
        self.assertEqual(self.rex_calls(), [])

    def test_send_needs_text(self):
        self.assert_usage_error(self.run_session("send", "advisor"))
        self.assert_usage_error(self.run_session("send", "advisor", ""))

    def test_wait_for_needs_a_file(self):
        self.assert_usage_error(self.run_session("wait-for", "advisor"))
        self.assert_usage_error(self.run_session("wait-for", "advisor", ""))
        self.assertEqual(self.rex_calls(), [])

    def test_block_needs_a_value_and_a_command(self):
        self.assert_usage_error(self.run_session("-b"))
        self.assert_usage_error(self.run_session("-b", ""))
        self.assert_usage_error(self.run_session("-b", "B1"))
        self.assertEqual(self.rex_calls(), [])

    def test_extra_arguments_are_refused(self):
        # So "-b" after the command cannot silently go to the default block.
        for args in (
            ("busy", "advisor", "-b"),
            ("send", "advisor", "hi", "-b", "B1"),
            ("tail", "advisor", "5", "-b"),
            ("wait", "advisor", "60", "x"),
            ("wait-for", "advisor", "t.done", "60", "x"),
        ):
            with self.subTest(args=args):
                self.assert_usage_error(self.run_session(*args))
        self.assertEqual(self.rex_calls(), [])

    def test_zero_is_a_whole_number(self):
        result = self.run_session("tail", "advisor", "0")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_lines_and_max_seconds_must_be_whole_numbers(self):
        # Bash would read 010 as octal (8 seconds), so a leading zero is refused.
        for args in (("tail", "advisor", "abc"), ("tail", "advisor", "-5"), ("wait", "advisor", "1x"), ("wait", "advisor", "HOME[$(touch F)]"), ("wait", "advisor", "010"), ("tail", "advisor", "08"), ("wait-for", "advisor", "t.done", "1x"), ("wait-for", "advisor", "t.done", "")):
            with self.subTest(args=args):
                self.assert_usage_error(self.run_session(*args))
        self.assertFalse((self.tmp / "F").exists())
        self.assertEqual(self.rex_calls(), [])

    def test_is_an_executable_bash_script(self):
        self.assertTrue(os.access(WF_SESSION, os.X_OK))
        self.assertEqual(WF_SESSION.read_text().splitlines()[0], "#!/usr/bin/env bash")

    def test_the_session_list_may_be_a_bare_list_and_labels_match_exactly(self):
        self.sessions.write_text(json.dumps([{"label": "advisor-old", "session_id": "S0"}, {"label": "advisor", "session_id": "S1"}, {"label": "advisor", "session_id": "S9"}]))
        self.run_session("busy", "advisor")
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1", *ONLY]])
        self.assertIn("no Rex session labelled advis", self.run_session("busy", "advis").stderr)

    def test_a_session_without_an_id_is_unknown(self):
        self.sessions.write_text(json.dumps({"sessions": [{"label": "advisor", "session_id": None}, {"label": "build"}]}))
        for label in ("advisor", "build"):
            with self.subTest(label=label):
                result = self.run_session("busy", label)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"no Rex session labelled {label}", result.stderr)
        self.assertEqual(self.calls_except_ls(), [])

    def test_an_unreadable_session_list_says_so(self):
        for text in ("Error: cannot connect to the Rex server", '{"sessions": null}', "3", '["advisor"]'):
            with self.subTest(text=text):
                self.sessions.write_text(text)
                result = self.run_session("busy", "advisor")
                self.assertEqual(result.returncode, 1)
                self.assertIn("cannot read the Rex session list", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("no Rex session labelled", result.stderr)

    def test_an_unknown_label_is_an_error_for_every_command(self):
        # Not read as an empty, idle screen: wait must not report a missing session done.
        for args in (("tail", "nobody"), ("busy", "nobody"), ("wait", "nobody", "60"), ("wait-for", "nobody", "t.done", "60"), ("send", "nobody", "hi")):
            with self.subTest(args=args):
                result = self.run_session(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("no Rex session labelled nobody", result.stderr)
        self.assertEqual(self.calls_except_ls(), [])


class CommandTest(WfSessionTest):
    def sends(self):
        return [call for call in self.calls_except_ls() if call[0] == "send"]

    def test_send_types_nothing_while_a_prompt_is_open(self):
        # Enter would choose the highlighted answer, which is Yes at a merge prompt.
        for name, prompt in PROMPTS.items():
            with self.subTest(prompt=name):
                self.log.unlink(missing_ok=True)
                self.set_screens("line 1\nline 2\n" + prompt)
                result = self.run_session("send", "build", "ok")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "wf-session: a prompt is open in build, so nothing was typed: Enter would choose its highlighted answer. Leave the prompt to the owner, and send this again once it is answered. If the screen shows no prompt, ask the owner to send it.\n")
                self.assertEqual(self.sends(), [])

    def test_send_does_not_press_enter_if_a_prompt_opens_while_it_types(self):
        (self.tmp / "count").unlink(missing_ok=True)
        self.set_screens(IDLE, OVER_A_DRAFT)
        result = self.run_session("send", "build", "ok")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "wf-session: a prompt opened in build while this was being typed, so Enter was not pressed. Leave the prompt to the owner. Once it is answered, read the screen before you send again: the text may still be in the input box. If the screen shows no prompt, ask the owner to send it.\n")
        self.assertEqual(self.sends(), [["send", "-s", "S2", *ONLY, "--", "ok"]])

    def test_send_reads_the_block_it_types_into(self):
        self.run_session("-b", "B7", "send", "build", "hi")
        self.assertEqual([call[0] for call in self.calls_except_ls()], ["capture", "send", "capture", "send"])
        for call in self.calls_except_ls():
            self.assertEqual(call[3:5], ["-b", "B7"])

    def test_send_works_while_the_session_is_busy_or_only_mentions_the_words(self):
        old = "press esc to cancel the prompt\n" + "".join(f"line {n}\n" for n in range(8))
        for name, screen in {"busy": BUSY, "a shell with nothing on it": "", "words higher up": old, "cancel on its own": "the build was cancelled\ncancel to stop\n"}.items():
            with self.subTest(screen=name):
                self.log.unlink(missing_ok=True)
                self.set_screens(screen)
                result = self.run_session("send", "build", "hi")
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertEqual(len(self.sends()), 2)

    def test_send_refuses_text_that_quotes_a_prompt(self):
        # On screen it would look like an open prompt, to this send and to later ones.
        for text in ("Press Esc to cancel it.", "esc to\nreject", "Send or clear your message to answer"):
            with self.subTest(text=text):
                self.log.unlink(missing_ok=True)
                result = self.run_session("send", "build", text)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, "wf-session: the text quotes words that mark an open prompt, such as \"esc to cancel\", so nothing was typed. Put the text in a file and send its path.\n")
                self.assertEqual(self.sends(), [])

    def test_the_help_says_send_refuses_while_a_prompt_is_open(self):
        text = " ".join(self.run_session("--help").stdout.split())
        self.assertIn("send types nothing and exits 1 while a prompt is open in LABEL", text)
        self.assertIn('It also refuses TEXT that quotes the words that end a prompt, such as "esc to cancel": put that text in a file and send its path.', text)

    def test_send_types_nothing_if_the_screen_cannot_be_read(self):
        self.env["FAKE_REX_FAIL_AT"] = "1"
        result = self.run_session("send", "build", "hi")
        self.assertEqual(result.returncode, 1)
        self.assertIn("rex capture failed for build", result.stderr)
        self.assertEqual(self.sends(), [])

    def test_send_types_the_text_then_presses_enter(self):
        result = self.run_session("send", "build", "do the task")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sends(), [["send", "-s", "S2", *ONLY, "--", "do the task"], ["send", "-s", "S2", *ONLY, "--", "\r"]])

    def test_send_passes_the_block_to_both_calls(self):
        for flag in ("-b", "--block"):
            with self.subTest(flag=flag):
                self.log.unlink(missing_ok=True)
                result = self.run_session(flag, "B7", "send", "build", "do the task")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.sends(),
                    [["send", "-s", "S2", "-b", "B7", "--", "do the task"], ["send", "-s", "S2", "-b", "B7", "--", "\r"]],
                )

    def test_send_text_is_passed_as_one_argument_after_the_end_of_flags(self):
        # rex parses flags with pflag: without --, text starting with - is read as flags
        # ("--help" prints rex's help, "- item" is an unknown flag).
        for text in ("-b x; echo $HOME 'quoted'", "--help", "- item"):
            with self.subTest(text=text):
                self.log.unlink(missing_ok=True)
                self.run_session("send", "build", text)
                self.assertEqual(self.sends()[0], ["send", "-s", "S2", *ONLY, "--", text])

    def test_send_pauses_a_second_before_pressing_enter(self):
        self.run_session("send", "build", "hi")
        sends = [call for call in self.rex_calls(times=True) if call[1] == "send"]
        self.assertGreaterEqual(sends[1][0] - sends[0][0], 1)

    def test_tail_prints_the_last_non_blank_lines(self):
        result = self.run_session("tail", "advisor", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "> \n  ? for shortcuts\n")
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1", *ONLY]])

    def test_tail_defaults_to_40_lines(self):
        self.set_screens("".join(f"line {n}\n" for n in range(60)))
        result = self.run_session("tail", "advisor")
        self.assertEqual(result.stdout.splitlines(), [f"line {n}" for n in range(20, 60)])

    def test_tail_passes_the_block(self):
        self.run_session("-b", "B2", "tail", "advisor")
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1", "-b", "B2"]])

    def test_busy_reads_the_footer(self):
        footers = {
            "* Working... (esc to interrupt)": 0,
            "Bash(make) still running": 0,
            "2 shells \u00b7 down to manage": 0,
            "1 agent \u00b7 running": 0,
            "3 background tasks": 0,
            "Waiting for 2 background agents": 0,
            "> ": 1,
            "ran 2 shells earlier": 1,
        }
        for footer, code in footers.items():
            with self.subTest(footer=footer):
                self.set_screens(f"output\n{footer}\n")
                self.assertEqual(self.run_session("busy", "advisor").returncode, code)

    def test_busy_reads_exactly_the_last_eight_lines(self):
        self.set_screens("esc to interrupt\n" + "".join(f"line {n}\n" for n in range(8)))
        self.assertEqual(self.run_session("busy", "advisor").returncode, 1)
        self.set_screens("esc to interrupt\n" + "".join(f"line {n}\n" for n in range(7)))
        self.assertEqual(self.run_session("busy", "advisor").returncode, 0)

    def test_a_blank_screen_is_idle_and_prints_nothing(self):
        self.set_screens("\n  \n\n")
        self.assertEqual(self.run_session("busy", "advisor").returncode, 1)
        result = self.run_session("tail", "advisor")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_failed_capture_is_an_error_not_an_idle_screen(self):
        self.set_screens(BUSY)
        (self.tmp / "t.done").write_text("done\n")
        for args in (("busy", "advisor"), ("tail", "advisor"), ("wait", "advisor", "60"), ("wait-for", "advisor", "t.done", "60"), ("wait-for", "advisor", "missing.done", "60")):
            with self.subTest(args=args):
                result = self.run_session("-b", "BAD", *args)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("block BAD not found", result.stderr)
                self.assertIn("wf-session: rex capture failed", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_busy_passes_the_block(self):
        self.run_session("-b", "B3", "busy", "advisor")
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1", "-b", "B3"]])

    def test_wait_needs_two_idle_readings_in_a_row_then_prints_the_last_40_lines(self):
        many = "".join(f"line {n}\n" for n in range(60)) + "> \n"
        self.set_screens(many, BUSY, many)  # idle, busy (starts the count again), idle, idle
        start = time.monotonic()
        result = self.run_session("-b", "B4", "wait", "advisor", "60", timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(time.monotonic() - start, 15)
        self.assertEqual(result.stdout.splitlines(), [f"line {n}" for n in range(21, 60)] + ["> "])
        self.assertTrue(all(call == ["capture", "-s", "S1", "-b", "B4"] for call in self.calls_except_ls()))
        self.assertEqual(len(self.calls_except_ls()), 5)  # four readings, then the screen

    def test_wait_gives_up_after_max_seconds(self):
        self.set_screens(BUSY)
        result = self.run_session("wait", "advisor", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("advisor not idle twice in a row after 1s", result.stderr)

    def test_max_seconds_defaults_to_3600(self):
        # A fake date: the start, a check one second before the hour is up, then the hour.
        clock = self.tmp / "clock"
        date = self.tmp / "bin" / "date"
        date.write_text(f"#!/bin/sh\nhead -n 1 {clock}\nsed 1d {clock} > {clock}.new && mv {clock}.new {clock}\n")
        date.chmod(0o755)
        self.set_screens(BUSY)
        for args in (("wait", "advisor"), ("wait-for", "advisor", "t.done")):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                clock.write_text("1000\n4599\n4600\n")
                result = self.run_session(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("after 3600s", result.stderr)
                self.assertEqual(len(self.calls_except_ls()), 1)


class WaitForTest(WfSessionTest):
    def test_prints_the_file_then_the_last_40_lines(self):
        self.set_screens("".join(f"line {n}\n" for n in range(60)))
        (self.tmp / "reports").mkdir()
        (self.tmp / "reports" / "t.done").write_text("PR 7 is open\nCI is green\n")
        # A relative FILE is read from the current directory, which is self.tmp here.
        for file in ("reports/t.done", str(self.tmp / "reports" / "t.done")):
            with self.subTest(file=file):
                self.log.unlink(missing_ok=True)
                result = self.run_session("-b", "B5", "wait-for", "advisor", file, "60")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ["PR 7 is open", "CI is green"] + [f"line {n}" for n in range(20, 60)])
                self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1", "-b", "B5"]] * 3)  # two readings, then the screen

    def test_an_idle_session_is_not_done_until_the_file_exists(self):
        # The case that made `wait` report a stop that had not happened: the screen
        # reads idle from the start. The file comes during reading 3, whose screen may
        # be older than the file, so readings 4 and 5 count.
        self.env.update(FAKE_REX_DONE_AT="3", FAKE_REX_DONE_FILE=str(self.tmp / "t.done"))
        result = self.run_session("wait-for", "advisor", "t.done", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "PR 7 is open")
        self.assertEqual(len(self.calls_except_ls()), 6)

    def test_the_file_is_not_enough_while_the_session_works(self):
        (self.tmp / "t.done").write_text("done\n")
        self.set_screens(IDLE, BUSY, IDLE)  # idle, busy (starts the count again), idle, idle
        result = self.run_session("wait-for", "advisor", "t.done", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls_except_ls()), 5)

    def test_the_timeout_says_what_was_missing(self):
        (self.tmp / "there.done").write_text("done\n")
        (self.tmp / "folder.done").mkdir()
        for screen, file, message in (
            (IDLE, "t.done", "no file t.done after 1s"),
            (IDLE, "folder.done", "no file folder.done after 1s"),
            (BUSY, "there.done", "advisor not idle twice in a row after 1s"),
        ):
            with self.subTest(file=file):
                self.set_screens(screen)
                result = self.run_session("wait-for", "advisor", file, "1")
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(f"wf-session: {message}", result.stderr)

    def test_file_text_never_runs_into_the_screen(self):
        self.set_screens("> \n")
        for text, lines in (("no newline at the end", ["no newline at the end", "> "]), ("", ["> "])):
            with self.subTest(text=text):
                (self.tmp / "t.done").write_text(text)
                self.assertEqual(self.run_session("wait-for", "advisor", "t.done", "60").stdout.splitlines(), lines)

    def test_a_file_name_may_start_with_a_dash(self):
        (self.tmp / "-n").write_text("done\n")
        result = self.run_session("wait-for", "advisor", "-n", "60")
        self.assertEqual((result.returncode, result.stdout.splitlines()[0]), (0, "done"), result.stderr)

    def test_a_failed_last_capture_prints_no_half_result(self):
        (self.tmp / "t.done").write_text("done\n")
        self.env["FAKE_REX_FAIL_AT"] = "3"  # two idle readings, then the session goes away
        result = self.run_session("wait-for", "advisor", "t.done", "60")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("wf-session: rex capture failed", result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "root can read any file")
    def test_an_unreadable_file_is_an_error(self):
        (self.tmp / "t.done").write_text("done\n")
        (self.tmp / "t.done").chmod(0)
        result = self.run_session("wait-for", "advisor", "t.done", "60")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("t.done", result.stderr)


# Each command with the arguments it needs. t.done exists where these are used.
EACH_COMMAND = (("tail", "build"), ("busy", "build"), ("send", "build", "hi"), ("wait", "build", "60"), ("wait-for", "build", "t.done", "60"))


class ChooseBlockTest(WfSessionTest):
    """Rex's default is the focused block, which can be a shell: text typed there runs as a command."""

    def setUp(self):
        super().setUp()
        (self.tmp / "t.done").write_text("done\n")

    def test_every_command_uses_the_block_that_runs_claude(self):
        shell = block("zsh", ZSH, focused=True, screen="shell screen\n")
        claude = block("claude", CLAUDE, screen="claude screen\n")
        self.env["REX_BLOCK"] = "block:zsh"
        for blocks in ((shell, claude), (claude, shell), (FILES, shell, claude)):
            self.set_blocks(*blocks)
            # The waits take 5 seconds each, so they run with one order only.
            for args in EACH_COMMAND if blocks[0] is shell else EACH_COMMAND[:3]:
                with self.subTest(args=args, blocks=[b["block_id"] for b in blocks]):
                    self.log.unlink(missing_ok=True)
                    result = self.run_session(*args)
                    self.assertEqual((result.returncode, result.stderr), (1 if args[0] == "busy" else 0, ""))
                    self.assertGreaterEqual(len(self.calls_except_ls()), 1)
                    for call in self.calls_except_ls():
                        self.assertEqual(call[1:5], ["-s", "S2", "-b", "block:claude"])
                    if args[0] not in ("busy", "send"):
                        self.assertEqual(result.stdout.splitlines()[-1], "claude screen")

    def test_no_block_or_more_than_one_running_claude_is_refused_with_a_list(self):
        vim = {"name": "vim", "argv0": "vim"}
        for blocks, message in (
            ((block("a", ZSH), block("b", vim)), "no block in build runs Claude, so nothing was typed and no screen was read. Choose one with -b BLOCK:\n  block:a  zsh\n  block:b  vim\n"),
            ((block("a", CLAUDE), block("b", ZSH), block("c", CLAUDE)), "more than one block in build runs Claude, so nothing was typed and no screen was read. Choose one with -b BLOCK:\n  block:a  claude\n  block:b  zsh\n  block:c  claude\n"),
        ):
            self.set_blocks(*blocks)
            # busy too: its exit 1 also means idle, so the message has to be there.
            for args in EACH_COMMAND:
                with self.subTest(args=args, message=message):
                    self.log.unlink(missing_ok=True)
                    result = self.run_session(*args)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "wf-session: " + message))
                    self.assertEqual(self.calls_except_ls(), [])

    def test_a_start_command_is_not_typed_when_two_shells_could_take_it(self):
        self.set_blocks(block("a", ZSH), block("b", ZSH))
        result = self.run_session("send", "build", "claude-kit addy --agent pdlc:builder")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no block in build runs Claude", result.stderr)
        self.assertEqual(self.calls_except_ls(), [])

    def test_a_block_picked_by_hand_is_used_whatever_runs_there(self):
        self.set_blocks(block("a", ZSH), block("b", ZSH))
        result = self.run_session("-b", "block:b", "send", "build", "make test")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual({tuple(call[3:5]) for call in self.calls_except_ls()}, {("-b", "block:b")})
        self.assertEqual(self.block_calls(), [])

    def test_a_block_of_another_kind_does_not_count(self):
        # It has no process method, so asking what it runs would be an error.
        for blocks in ((FILES, block("only", ZSH)), (block("only", ZSH), FILES)):
            with self.subTest(blocks=[b["block_id"] for b in blocks]):
                self.set_blocks(*blocks)
                self.log.unlink(missing_ok=True)
                result = self.run_session("tail", "build", "1")
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "  ? for shortcuts\n", ""))
                self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S2", *ONLY]])

    def test_a_session_with_no_terminal_block_is_an_error(self):
        for blocks in ((), (FILES,)):
            self.set_blocks(*blocks)
            for args in EACH_COMMAND:
                with self.subTest(args=args, blocks=len(blocks)):
                    result = self.run_session(*args)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "wf-session: build has no terminal block, so Claude is not running there and nothing was typed\n"))
        self.assertEqual(self.calls_except_ls(), [])

    def test_the_block_is_chosen_once_and_named_in_every_call(self):
        # A tab opened during a wait, or between the text and Enter, would else take over.
        for args in (("send", "build", "hi"), ("wait", "build", "60")):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.run_session(*args).returncode, 0)
                self.assertEqual([call for call in self.block_calls() if call[1] == "ls"], [["block", "ls", "-s", "S2", "--json"]])
                self.assertGreaterEqual(len(self.calls_except_ls()), 3)
                for call in self.calls_except_ls():
                    self.assertEqual(call[1:5], ["-s", "S2", *ONLY])

    def test_blocks_that_cannot_be_listed_are_an_error(self):
        no_id = {k: v for k, v in FILES.items() if k != "block_id"} | {"flavor": TERMINAL}
        for text in ("Error: cannot connect", "", "3", '{"blocks": null}', '{"blocks": ["a"]}', '{"blocks": [{"block_id": "block:a"}]}', json.dumps({"blocks": [no_id]}), json.dumps({"blocks": [no_id | {"block_id": None}]}), json.dumps({"blocks": [no_id | {"block_id": ""}]}), json.dumps({"blocks": [no_id | {"block_id": 7}]})):
            self.blocks.write_text(text)
            for args in EACH_COMMAND:
                with self.subTest(text=text, args=args):
                    result = self.run_session(*args)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "wf-session: cannot read the blocks of build from rex block ls, so nothing was typed\n"))
        self.assertEqual(self.calls_except_ls(), [])

    def test_a_failed_block_list_is_an_error_even_when_it_printed_one(self):
        self.env["FAKE_REX_BLOCK_LS_EXIT"] = "1"
        for args in EACH_COMMAND:
            with self.subTest(args=args):
                result = self.run_session(*args)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "wf-session: cannot read the blocks of build from rex block ls, so nothing was typed\n"))
        self.assertEqual(self.calls_except_ls(), [])

    def test_a_block_that_cannot_be_read_is_an_error_though_another_runs_claude(self):
        # The unread one could run Claude too.
        unreadable = "wf-session: Rex cannot say what block:x in build runs, so nothing was typed. Choose the block where Claude is running with -b BLOCK; rex block ls -s build lists them.\n"
        for process, message in (
            (None, "Error: block target not found\n" + unreadable),
            ("not JSON", unreadable),
            ("3", unreadable),
            ({"child": {"name": "claude"}}, unreadable),
            ({"foreground": None}, unreadable),
            ({"foreground": {}}, unreadable),
            ({"foreground": {"pid": 7, "name": ""}}, unreadable),
            ({"foreground": {"name": 7}}, unreadable),
        ):
            unread = block("x", None, process=process)
            for blocks in ((unread, block("claude", CLAUDE)), (block("claude", CLAUDE), unread)):
                with self.subTest(process=process, first=blocks[0]["block_id"]):
                    self.set_blocks(*blocks)
                    result = self.run_session("send", "build", "hi")
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", message))
        self.assertEqual(self.calls_except_ls(), [])

    def test_a_program_is_named_the_way_rex_names_it(self):
        # The first of script, argv0 and name that is there, by the last part of its path.
        for foreground, name in (
            ({"script": "/opt/bin/claude", "argv0": "node", "name": "node"}, "claude"),
            ({"script": "/opt/bin/run.js", "argv0": "claude", "name": "claude"}, "run.js"),
            ({"argv0": "/opt/bin/claude", "name": "node"}, "claude"),
            ({"argv0": "vim", "name": "claude"}, "vim"),
            ({"script": "", "argv0": "", "name": "claude"}, "claude"),
            ({"argv0": "claude-kit", "name": "bash"}, "claude-kit"),
        ):
            with self.subTest(foreground=foreground):
                self.set_blocks(block("a", foreground), block("b", ZSH))
                result = self.run_session("tail", "build")
                if name == "claude":
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                else:
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(f"\n  block:a  {name}\n", result.stderr)

    def test_a_prompt_open_in_claudes_block_stops_send_while_a_shell_is_focused(self):
        self.set_blocks(block("zsh", ZSH, focused=True, screen="$ \n"), block("claude", CLAUDE, screen=PROMPTS["merge"]))
        result = self.run_session("send", "build", "ok")
        self.assertEqual(result.returncode, 1)
        self.assertIn("a prompt is open in build", result.stderr)
        self.assertEqual([call[0] for call in self.calls_except_ls()], ["capture"])

    def test_the_help_says_how_the_block_is_chosen(self):
        text = " ".join(self.run_session("--help").stdout.split())
        self.assertIn("without it, wf-session uses the session's only terminal block, or, if it has more, the one where Claude is running, whatever block is focused or REX_BLOCK names", text)
        self.assertIn("If it has more than one, and none of them or more than one runs Claude, wf-session types nothing, lists the blocks and exits 1.", text)


STARTS_CLAUDE = (
    "claude-kit addy --agent pdlc:advisor --effort high -n acme-advisor",
    "claude-kit addy --agent pdlc:builder --effort high -n acme-build-task-3",
    "claude --agent pdlc:coordinator --effort high -n acme-coordinator",
    "mise exec -- claude-kit addy --agent pdlc:builder",
    "/Users/someone/.local/bin/mise exec -- claude --agent pdlc:advisor",
    "mise exec python@3.14 -- claude-kit addy --agent pdlc:builder",
    "asdf exec claude-kit addy --agent pdlc:builder",
    "mise x -- /opt/bin/claude --agent pdlc:builder",
    "asdf exec claude --agent pdlc:builder -- go",
    "claude-kit addy --agent pdlc:builder 'first line\nsecond; line & more | and more'",
    'claude-kit addy --agent pdlc:builder "first line\nsecond; line & more"',
    "claude --agent pdlc:advisor 'first line\rsecond'",
    "claude\t--agent\tpdlc:advisor",
    "claude --agent pdlc:advisor ''",
    "claude -n acme#1 --agent pdlc:advisor",
    "mise exec -- claude --agent pdlc:advisor 'a=b'",
    # As pdlc starts a role: with agent view turned off, so that it cannot move to the background.
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit addy --agent pdlc:builder --effort high -n acme-build-task-3",
    # A builder also gets the reports folder of the main checkout, whose path may have a space in it.
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit addy --agent pdlc:builder --effort high --add-dir '/Users/someone/my code/acme/.claude/advisor/reports' -n acme-build-task-3",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent pdlc:coordinator",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 mise exec -- claude-kit addy --agent pdlc:builder",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 asdf exec claude-kit addy --agent pdlc:builder",
)
DOES_NOT_START_CLAUDE = (
    "Restart the builder with claude-kit addy --agent pdlc:builder",
    "Use mise exec -- claude-kit addy --agent pdlc:builder",
    "Restart claude-kit addy --agent pdlc:builder",
    "claude-kit addy --agent pdlc:builder didn't start",
    "claude quit in the other tab, look at it",
    "claude-kit addy 'ask it about --agent'",
    "mise exec -- npm test",
    "python3 --version",
    "mise exec -- npm test -- claude --agent x",
    "mise exec",
    "mise exec --",
    "mise run -- claude --agent x",
    "mise exec --agent x -- claude",
    "--agent claude",
    "claude-kits --agent x",
    "claude --agent:x",
    " ",
    # Several commands: a shell would run each one.
    "claude quit; touch RAN1; restart it with --agent x",
    "claude quit\ntouch RAN1\nrestart it with --agent x",
    "claude quit\rtouch RAN1\rrestart it with --agent x",
    "claude --agent x\nrm y",
    "claude --agent x;rm y",
    "claude --agent x && rm y",
    "claude --agent x & rm y",
    "claude --agent x | sh",
    "claude --agent x&rm y",
    "claude --agent x|sh",
    "mise exec -- claude --agent x; rm y",
    # Any other variable or value: PATH decides which claude runs, and others can load code into it.
    "PATH=/tmp claude-kit addy --agent x",
    "PATH=/tmp exec claude-kit addy --agent x",
    "PATH=/tmp x -- claude --agent x",
    "CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env claude --agent x",
    "env PATH=/tmp claude --agent x",
    "env -i CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "/tmp/env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=0 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW= claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=11 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1;ls claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x; ls",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1$(ls) claude --agent x",
    "env MY_CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 PATH=/tmp claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 PATH=/tmp exec claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 PATH=/tmp x -- claude --agent x",
    "env PATH=/tmp CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env PATH=/tmp claude --agent x CLAUDE_CODE_DISABLE_AGENT_VIEW=1",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 npm test",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 mise exec -- npm test",
    "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 mise exec -- PATH=/tmp claude --agent x",
    "mise exec -- env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude --agent x",
    *(
        front + text
        for front in ("", "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 ")
        for text in (
            # A value that ends in /claude does not make the variable the program.
            "CLAUDE_BIN=/opt/bin/claude claude-kit addy --agent x",
            "PATH=/tmp/claude claude --agent x",
            "PATH=/tmp/claude rm --agent x",
            "PATH=/tmp/claude exec claude --agent x",
            "FOO=1 claude --agent x",
            "FOO=1 exec claude --agent x",
            "mise exec -- CLAUDE_BIN=/b/claude claude-kit a --agent x",
            "mise exec CLAUDE_BIN=/b/claude claude-kit a --agent x",
        )
    ),
)


class ShellInFrontTest(WfSessionTest):
    """A session with one block: Claude may have quit and left its shell in front, or not have started yet."""

    def setUp(self):
        super().setUp()
        self.set_blocks(block("only", ZSH))

    def typed(self):
        return [call[-1] for call in self.calls_except_ls() if call[0] == "send"]

    def test_a_command_that_starts_claude_is_typed(self):
        # The coordinators start every role this way, so it is typed when Rex cannot say what runs there, too.
        for process in ({"foreground": ZSH}, None):
            self.set_blocks(block("only", None, process=process))
            for command in STARTS_CLAUDE:
                for text in (command, command + " 'Read a.txt and do it. Whenever you stop, say so.'"):
                    with self.subTest(text=text, process=process):
                        self.log.unlink(missing_ok=True)
                        result = self.run_session("send", "build", text)
                        self.assertEqual((result.returncode, result.stderr), (0, ""))
                        self.assertEqual(self.typed(), [text, "\r"])
                        self.assertEqual([call[1] for call in self.block_calls()], ["ls", "call"])

    def open_asking_shell(self):
        folder = self.tmp / "shell"
        folder.mkdir()
        shell = ShellTerminal(folder, startup=ASKS["bash"])
        self.addCleanup(shell.close)
        shell.read_until("Source it? ")
        self.set_blocks(block("only", shell.process["foreground"]))
        return shell

    def test_a_failed_reading_does_not_type_into_a_shell_that_asks(self):
        self.open_asking_shell()
        self.env["PDLC_PROMPT_SECONDS"] = "1"
        for reading in ("1", "2"):
            with self.subTest(reading):
                self.log.unlink(missing_ok=True)
                self.env["FAKE_REX_NO_READING_AT"] = reading
                result = self.run_session("send", "advisor", "claude-kit addy --agent pdlc:builder")
                self.assertEqual((result.returncode, self.typed()), (1, []))
                self.assertIn("not at its prompt, so nothing was typed", result.stderr)

    def test_a_bad_number_of_seconds_is_refused_before_a_start_command_is_typed(self):
        for seconds in ("abc", "", "0", "-1", "nan", "inf"):
            with self.subTest(seconds):
                self.env["PDLC_PROMPT_SECONDS"] = seconds
                result = self.run_session("send", "advisor", "claude-kit addy --agent pdlc:builder", timeout=10)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertEqual(result.stderr, f"wf-session: PDLC_PROMPT_SECONDS must be a number of seconds above 0, not {seconds!r}.\n")
                self.assertEqual(self.typed(), [])

    def test_a_start_command_is_not_typed_into_another_program_and_send_names_it(self):
        self.env["PDLC_PROMPT_SECONDS"] = "1"
        self.set_blocks(block("only", {**CLAUDE, "pid": os.getpid()}))
        for failed in ("", "2 3 4 5 6 7 8 9"):  # what an earlier reading said still counts
            with self.subTest(failed):
                self.log.unlink(missing_ok=True)
                self.env["FAKE_REX_NO_READING_AT"] = failed
                began = time.monotonic()
                result = self.run_session("send", "advisor", "claude-kit addy --agent pdlc:builder")
                self.assertGreaterEqual(time.monotonic() - began, 1)  # a startup file can run a program for a moment
                self.assertEqual((result.returncode, self.typed()), (1, []))
                self.assertEqual(result.stderr, "wf-session: claude is in front in advisor, and a start command needs a shell there, so nothing was typed. Read the screen with wf-session tail advisor. Send this again only if the shell is back in front.\n")

    def test_send_names_the_program_that_was_in_front_last(self):
        self.env["PDLC_PROMPT_SECONDS"] = "2"
        self.set_blocks(block("only", {"name": "vim", "pid": os.getpid()}))
        threading.Timer(0.8, self.set_blocks, [block("only", {**CLAUDE, "pid": os.getpid()})]).start()
        result = self.run_session("send", "advisor", "claude-kit addy --agent pdlc:builder")
        self.assertEqual((result.returncode, self.typed()), (1, []))
        self.assertIn("wf-session: claude is in front in advisor", result.stderr)

    def test_a_start_command_waits_for_the_prompt_of_the_shell(self):
        shell = self.open_asking_shell()
        start = "claude-kit addy --agent pdlc:builder"
        self.env["PDLC_PROMPT_SECONDS"] = "1"
        result = self.run_session("send", "advisor", start)
        self.assertEqual((result.returncode, self.typed()), (1, []))
        self.assertIn("not at its prompt, so nothing was typed", result.stderr)
        shell.type("n")
        del self.env["PDLC_PROMPT_SECONDS"]
        result = self.run_session("send", "advisor", start)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.typed()[0], start)

    def test_the_start_commands_in_the_docs_are_typed(self):
        # The coordinator types what these files say, so the rule here must take each of them.
        found = {}
        for name in ("agents/coordinator.md", "docs/setup.md"):
            text = (REPO / name).read_text(encoding="utf-8")
            code = re.findall(r"(?ms)^```sh\n(.*?)\n```$", text) + re.findall(r"`([^`\n]+)`", text)
            for command in code:
                command = re.sub(r'^wf-session send \S+ "(.*)"$', r"\1", command)
                # One that ends in ... shows only what goes in front.
                if re.search(r"\bclaude(-kit <kit>)? (--agent pdlc:|\.\.\.$)", command):
                    found.setdefault(name, []).append(command.replace("...", "--agent pdlc:builder"))
        self.assertEqual({name: len(commands) for name, commands in found.items()}, {"agents/coordinator.md": 3, "docs/setup.md": 3})
        for name, commands in found.items():
            for command in commands:
                off = "env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 "
                self.assertTrue(command.startswith(off), command)
                # A coordinator that runs older agent text types it without the variable.
                for text in (command, command.removeprefix(off)):
                    with self.subTest(file=name, text=text):
                        self.log.unlink(missing_ok=True)
                        result = self.run_session("send", "build", text)
                        self.assertEqual((result.returncode, result.stderr), (0, ""))
                        self.assertEqual(self.typed(), [text, "\r"])

    def test_a_start_command_may_end_with_a_new_line(self):
        self.assertEqual(self.run_session("send", "build", "claude --agent pdlc:advisor\n").returncode, 0)
        self.assertEqual(self.typed(), ["claude --agent pdlc:advisor\n", "\r"])

    def test_any_other_text_is_refused_and_the_block_in_the_message_takes_it(self):
        for text in DOES_NOT_START_CLAUDE:
            with self.subTest(text=text):
                self.log.unlink(missing_ok=True)
                result = self.run_session("send", "build", text)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertEqual(result.stderr, "wf-session: a shell is in front in build, so Claude is not running there and nothing was typed. Start Claude again before you send it a message. If this is a command meant for the shell, name its block: wf-session -b block:only send build TEXT\n")
                self.assertEqual(self.calls_except_ls(), [])
        result = self.run_session("-b", "block:only", "send", "build", "python3 --version")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.typed(), ["python3 --version", "\r"])

    def test_every_shell_is_known(self):
        for name in ("sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh", "ash", "nu", "pwsh", "xonsh", "elvish", "login"):
            for foreground in ({"name": name}, {"name": "x", "argv0": f"-{name}"}, {"name": "x", "argv0": f"/bin/{name}"}):
                with self.subTest(foreground=foreground):
                    self.set_blocks(block("only", foreground))
                    result = self.run_session("send", "build", "hi")
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("a shell is in front in build", result.stderr)

    def test_send_types_when_claude_or_another_program_is_in_front(self):
        # By Rex's rule a script's own name wins over its shell's. Rex 1.0.1 sets script for
        # a Python program, but not for a bash script, which it reports as bash.
        for foreground in (CLAUDE, {"name": "vim", "argv0": "vim"}, {"script": "/opt/deploy.sh", "argv0": "/bin/bash", "name": "bash"}):
            with self.subTest(foreground=foreground):
                self.log.unlink(missing_ok=True)
                self.set_blocks(block("only", foreground))
                result = self.run_session("send", "build", "hi")
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertEqual(self.typed(), ["hi", "\r"])

    def test_send_is_an_error_when_rex_cannot_say_what_is_in_front(self):
        for process in (None, {"foreground": None}):
            with self.subTest(process=process):
                self.set_blocks(block("only", None, process=process))
                result = self.run_session("send", "build", "hi")
                self.assertEqual(result.returncode, 1)
                self.assertIn("Rex cannot say what block:only in build runs", result.stderr)
                self.assertNotIn("Claude is not running", result.stderr)
                self.assertEqual(self.calls_except_ls(), [])

    def test_the_other_commands_do_not_ask_what_runs_there(self):
        (self.tmp / "t.done").write_text("done\n")
        self.set_blocks(block("only", None, process=None))
        for args in EACH_COMMAND:
            if args[0] != "send":
                with self.subTest(args=args):
                    self.log.unlink(missing_ok=True)
                    result = self.run_session(*args)
                    self.assertEqual((result.returncode, result.stderr), (1 if args[0] == "busy" else 0, ""))
                    self.assertEqual([call[1] for call in self.block_calls()], ["ls"])

    def test_the_help_says_what_send_types_at_a_shell(self):
        text = " ".join(self.run_session("--help").stdout.split())
        self.assertIn("In a session with one terminal block and a shell in front, Claude is not running, so send types only a single command that starts it: claude or claude-kit with --agent, with or without a launcher such as mise exec -- before it. env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 may stand in front of all that, as in every command that starts a role, and no other variable may. -b skips this check.", text)
        self.assertIn("With -b, send does not wait: it types at once, whatever runs there.", text)


class StateTest(WfSessionTest):
    """`state` is how wf-inbox reads a screen: one reading, for the state and the lines both."""

    def state(self, *args):
        self.log.unlink(missing_ok=True)
        return self.run_session("state", *args)

    def test_prints_the_state_then_the_last_lines_of_the_same_reading(self):
        for name, screen, state in (("idle", IDLE, "idle"), ("busy", BUSY, "busy"), *((n, s, "prompt") for n, s in PROMPTS.items())):
            with self.subTest(screen=name):
                self.set_screens(screen)
                result = self.state("build", "2")
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                shown = [line for line in screen.splitlines() if line.strip()]
                self.assertEqual(result.stdout.splitlines(), [state, *shown[-2:]])
                self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S2", *ONLY]])

    def test_an_open_prompt_counts_before_work_in_the_background(self):
        self.set_screens(PROMPTS["merge"] + "  1 shell \u00b7 esc to interrupt\n")
        self.assertEqual(self.state("build", "1").stdout.splitlines()[0], "prompt")

    def test_prints_40_lines_unless_told_otherwise(self):
        self.set_screens("".join(f"row {n}\n" for n in range(60)))
        self.assertEqual(self.state("build").stdout.splitlines(), ["idle", *(f"row {n}" for n in range(20, 60))])

    def test_a_blank_screen_is_idle_with_no_lines(self):
        self.set_screens("  \n\n")
        self.assertEqual(self.state("build").stdout, "idle\n")

    def test_a_failed_capture_is_an_error_that_prints_no_state(self):
        self.env["FAKE_REX_FAIL_AT"] = "1"
        result = self.state("build")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("wf-session: rex capture failed for build", result.stderr)

    def test_a_block_picked_by_hand_is_the_one_read(self):
        self.set_blocks(block("zsh", ZSH, screen="$\n"), block("claude", CLAUDE, screen="claude screen\n"))
        result = self.run_session("-b", "block:claude", "state", "build")
        self.assertEqual(result.stdout, "idle\nclaude screen\n")
        self.assertEqual(self.block_calls(), [])

    def test_needs_a_label_and_a_whole_number(self):
        for args in ((), ("",), ("build", "x"), ("build", "5", "x")):
            with self.subTest(args=args):
                self.assert_usage_error(self.state(*args))

    def test_the_help_lists_it(self):
        self.assertIn("wf-session state LABEL [LINES]", self.run_session("--help").stdout)


class SessionIdTest(WfSessionTest):
    def test_a_session_id_works_in_place_of_a_label(self):
        # The only way to name a session with no label, or one of two with the same label.
        self.sessions.write_text(json.dumps({"sessions": [{"label": "twin", "session_id": "S1"}, {"label": "twin", "session_id": "S2"}, {"session_id": "S3"}]}))
        for wanted, found in (("twin", "S1"), ("S1", "S1"), ("S2", "S2"), ("S3", "S3")):
            with self.subTest(wanted=wanted):
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.run_session("tail", wanted).returncode, 0)
                self.assertEqual(self.calls_except_ls(), [["capture", "-s", found, *ONLY]])

    def test_an_id_wins_over_a_label_that_copies_it(self):
        self.sessions.write_text(json.dumps({"sessions": [{"label": "S2", "session_id": "S1"}, {"label": "build", "session_id": "S2"}]}))
        self.assertEqual(self.run_session("tail", "S2").returncode, 0)
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S2", *ONLY]])


class SharedCodeTest(WfSessionTest):
    def test_finds_the_plugins_lib_folder_through_a_link(self):
        link = self.tmp / "wf-session"
        link.symlink_to(WF_SESSION)
        self.set_blocks(block("zsh", ZSH), block("claude", CLAUDE, screen="claude screen\n"))
        result = subprocess.run([str(link), "tail", "build"], capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=60)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "claude screen\n", ""))

    def test_the_shared_code_parses_on_an_old_python(self):
        # wf-session runs it with whatever python3 is on PATH.
        ast.parse((REPO / "lib" / "pdlc_rex.py").read_text(), feature_version=(3, 7))


if __name__ == "__main__":
    unittest.main()
