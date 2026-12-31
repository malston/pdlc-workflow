"""Tests for pdlc_rex.wait_for_prompt, with real shells in real terminals."""

import shutil
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "lib"), str(REPO / "tests")]
import pdlc_rex  # noqa: E402
from shell_terminal import ASKS, ShellTerminal  # noqa: E402

SHELLS = [shell for shell in ASKS if shutil.which(shell, path="/bin")]


class WaitForPromptTest(unittest.TestCase):
    def open(self, shell, startup=""):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        terminal = ShellTerminal(folder.name, shell, startup)
        self.addCleanup(terminal.close)
        return terminal

    def wait(self, terminal, seconds):
        return pdlc_rex.wait_for_prompt(lambda: terminal.process, seconds)

    def test_a_shell_at_its_prompt_is_ready(self):
        for shell in SHELLS:
            with self.subTest(shell):
                self.assertIs(self.wait(self.open(shell), 20), True)

    def test_a_shell_that_asks_something_is_ready_only_after_the_answer(self):
        for shell in SHELLS:
            with self.subTest(shell):
                terminal = self.open(shell, ASKS[shell])
                terminal.read_until("Source it? ")
                self.assertIs(self.wait(terminal, 1), False)
                threading.Timer(0.5, terminal.type, ["n"]).start()
                self.assertIs(self.wait(terminal, 20), True)

    def test_a_shell_that_is_still_starting_is_waited_for(self):
        for shell in SHELLS:
            with self.subTest(shell):
                began = time.monotonic()
                self.assertIs(self.wait(self.open(shell, "sleep 2"), 20), True)
                self.assertGreater(time.monotonic() - began, 1.5)

    def test_a_startup_file_that_asks_for_a_password_is_not_a_prompt(self):
        terminal = self.open("bash", "stty -echo; echo asking; sleep 2; stty echo")
        terminal.read_until("asking")
        self.assertIs(self.wait(terminal, 1), False)

    def test_it_has_to_look_like_a_prompt_twice_in_a_row(self):
        terminal = self.open("bash")
        self.assertIs(self.wait(terminal, 20), True)
        at_prompt = termios.tcgetattr(terminal.terminal)
        with_echo = [*at_prompt[:3], at_prompt[3] | termios.ECHO, *at_prompt[4:]]
        settings = [at_prompt, with_echo, at_prompt, at_prompt]
        readings = []

        def read_process():
            termios.tcsetattr(terminal.terminal, termios.TCSANOW, settings[len(readings)])
            readings.append(1)
            return terminal.process

        self.assertIs(pdlc_rex.wait_for_prompt(read_process, 20), True)
        self.assertEqual(len(readings), len(settings))

    def test_another_program_in_front_is_never_a_prompt(self):
        terminal = self.open("bash")
        self.assertIs(self.wait(terminal, 20), True)
        terminal.process["foreground"].update(name="claude", argv0="claude")
        self.assertIs(self.wait(terminal, 0.5), False)

    def readings(self, seconds, *names):
        """What wait_for_prompt says after these readings, the last one again and again, how many it took, and how long."""
        asking, ready = self.open("bash", ASKS["bash"]), self.open("bash")
        asking.read_until("Source it? ")
        self.assertIs(self.wait(ready, 20), True)
        processes = {"not ready": asking.process, "ready": ready.process, "failed": None}
        taken = []

        def read_process():
            taken.append(names[min(len(taken), len(names) - 1)])
            return processes[taken[-1]]

        began = time.monotonic()
        found = pdlc_rex.wait_for_prompt(read_process, seconds)
        return found, len(taken), time.monotonic() - began

    def test_failed_readings_do_not_undo_what_an_earlier_one_said(self):
        for said in (["not ready", "not ready"], ["ready"]):
            with self.subTest(said):
                found, _, took = self.readings(1, *said, "failed")
                self.assertIs(found, False)
                self.assertGreaterEqual(took, 1)

    def test_the_wait_goes_on_after_a_failed_reading(self):
        found, taken, _ = self.readings(20, "not ready", "not ready", "failed", "ready")
        self.assertEqual((found, taken), (True, 5))

    def test_a_failed_reading_starts_the_count_of_two_again(self):
        found, taken, _ = self.readings(20, "ready", "failed", "ready", "ready", "not ready")
        self.assertEqual((found, taken), (True, 4))

    def test_cannot_say_only_when_no_reading_could(self):
        for process in (None, {}, {"foreground": None}, {"foreground": {"name": "zsh"}}, {"foreground": {"name": "zsh", "pid": "7"}}, {"foreground": {"pid": 7}}):
            with self.subTest(process):
                began = time.monotonic()
                self.assertIsNone(pdlc_rex.wait_for_prompt(lambda: process, 0.2))
                self.assertGreaterEqual(time.monotonic() - began, 0.2)

    def test_a_process_that_is_gone_is_not_at_a_prompt(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        process = {"foreground": {"name": "zsh", "pid": gone.pid}}
        self.assertIs(pdlc_rex.wait_for_prompt(lambda: process, 0.5), False)
