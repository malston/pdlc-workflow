"""Tests for bin/wf-session, with a fake rex on PATH that records its arguments.

The real rex needs the Rex app, so the fake serves a session list and a screen
from files and logs every call. PATH is the fake's folder plus /usr/bin:/bin,
so on macOS the script runs under the system bash 3.2.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WF_SESSION = REPO / "bin" / "wf-session"

FAKE_REX = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
with open(os.environ["FAKE_REX_LOG"], "a") as log:
    log.write(json.dumps([time.time(), *sys.argv[1:]]) + "\\n")
if sys.argv[1:3] == ["session", "ls"]:
    print(Path(os.environ["FAKE_REX_SESSIONS"]).read_text())
elif sys.argv[1] == "capture":
    if "-b" in sys.argv and sys.argv[sys.argv.index("-b") + 1] == "BAD":
        sys.exit("Error: block BAD not found")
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
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "FAKE_REX_LOG": str(self.log),
            "FAKE_REX_SESSIONS": str(self.sessions),
            "FAKE_REX_SCREENS": str(self.screens),
            "FAKE_REX_COUNT": str(self.tmp / "count"),
        }

    def set_screens(self, *screens):
        """The screens capture serves in turn; the last one repeats."""
        for old in self.screens.iterdir():
            old.unlink()
        for number, text in enumerate(screens):
            (self.screens / f"{number:03}.txt").write_text(text, encoding="utf-8")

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
        return [call for call in self.rex_calls() if call[:2] != ["session", "ls"]]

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
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1"]])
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
        self.assertEqual(self.sends(), [["send", "-s", "S2", "--", "ok"]])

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
        self.assertEqual(self.sends(), [["send", "-s", "S2", "--", "do the task"], ["send", "-s", "S2", "--", "\r"]])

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
                self.assertEqual(self.sends()[0], ["send", "-s", "S2", "--", text])

    def test_send_pauses_a_second_before_pressing_enter(self):
        self.run_session("send", "build", "hi")
        sends = [call for call in self.rex_calls(times=True) if call[1] == "send"]
        self.assertGreaterEqual(sends[1][0] - sends[0][0], 1)

    def test_tail_prints_the_last_non_blank_lines(self):
        result = self.run_session("tail", "advisor", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "> \n  ? for shortcuts\n")
        self.assertEqual(self.calls_except_ls(), [["capture", "-s", "S1"]])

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


if __name__ == "__main__":
    unittest.main()
