"""How Rex describes a terminal block, the program in front in it, and whether its shell is at the prompt.

wf-session and wf-inbox share it, so both name a program the same way. wf-start
and wf-session wait for the prompt before they type a command into a new shell.
wf-session runs it with whatever python3 is on PATH, so keep the syntax valid
on Python 3.7.
"""

import math
import os
import subprocess
import termios
import time

# The flavor of a terminal block. Only these can say what they run.
TERMINAL = "com.superlogical.terminal.shell"
SHELLS = ("sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh", "ash", "nu", "pwsh", "xonsh", "elvish", "login")


def program_in_front(process):
    """The name of the program in front, by the rule Rex names a process with, or None.

    process is what `rex block call ... process` prints, read as JSON. None
    means that Rex did not say.
    """
    try:
        front = process["foreground"]
        return (front.get("script") or front.get("argv0") or front.get("name")).split("/")[-1] or None
    except (KeyError, TypeError, AttributeError):
        return None


def at_prompt(process):
    """Whether the shell in front waits at its prompt. None means that Rex did not say what is in front.

    At the prompt a shell edits the line itself, so it has turned off the
    terminal's own line input and echo. While it still starts, or a startup file
    asks something, the echo is usually on. A question that reads its answer with
    the shell's line editor, or key by key without echo, looks like the prompt:
    SPEC.md, "Waiting for the prompt", names the ones seen.
    """
    try:
        pid = process["foreground"]["pid"]
    except (KeyError, TypeError):
        return None
    name = program_in_front(process)
    if type(pid) is not int or not name:
        return None
    if name.lstrip("-") not in SHELLS:
        return False
    try:
        found = subprocess.run(["ps", "-o", "tty=", "-p", str(pid)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        terminal = os.open("/dev/" + found.stdout.decode().strip(), os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            return not termios.tcgetattr(terminal)[3] & (termios.ICANON | termios.ECHO)
        finally:
            os.close(terminal)
    except (OSError, termios.error):  # it has just ended, or its terminal is not ready
        return False


def prompt_seconds(default):
    """How many seconds to wait for the prompt: PDLC_PROMPT_SECONDS, else the default. Raises ValueError if no wait can be that long."""
    value = os.environ.get("PDLC_PROMPT_SECONDS")
    if value is None:
        return default
    try:
        seconds = float(value)
    except ValueError:
        seconds = 0
    if not 0 < seconds < math.inf:  # nan is refused here too
        raise ValueError("PDLC_PROMPT_SECONDS must be a number of seconds above 0, not {!r}.".format(value))
    return seconds


def wait_for_prompt(read_process, seconds):
    """Wait until the shell in front is at its prompt. False if it is not by then, None if Rex could not say even once.

    read_process returns what `rex block call ... process` prints, read as JSON, or None if it failed.
    """
    end = time.monotonic() + seconds
    ready = 0
    result = None
    while True:
        now = at_prompt(read_process())
        if now is not None:
            result = False
        ready = ready + 1 if now else 0
        if ready == 2:  # a startup file can turn both off for a moment too
            return True
        if time.monotonic() >= end:
            return result
        time.sleep(0.3)
