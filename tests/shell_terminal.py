"""A real shell in a real terminal, and what Rex says about it, for the tests of typing into one."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

# Asks a question while the shell starts, as the dotenv plugin of Oh My Zsh does.
ASKS = {"zsh": 'echo -n "Source it? "; read -k 1 answer; echo', "bash": 'read -r -n 1 -p "Source it? " answer; echo'}
# Makes the terminal the shell's own, so that ps can name it.
TAKE_TERMINAL = "import fcntl, os, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); os.execv(sys.argv[1], sys.argv[1:])"


class ShellTerminal:
    def __init__(self, folder, shell="bash", startup=""):
        """Start the shell with these startup lines. Its files are in the folder."""
        folder = Path(folder)
        (folder / ".zshrc").write_text(f"PS1='ready> '\n{startup}\n")
        (folder / "bashrc").write_text(f"PS1='ready> '\n{startup}\n")
        flags = {"zsh": ["-i"], "bash": ["--noprofile", "--rcfile", str(folder / "bashrc"), "-i"]}[shell]
        env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "ZDOTDIR": str(folder), "TERM": "xterm", "BASH_SILENCE_DEPRECATION_WARNING": "1"}
        self.terminal, inside = os.openpty()
        self.shell = subprocess.Popen(
            [sys.executable, "-c", TAKE_TERMINAL, f"/bin/{shell}", *flags], stdin=inside, stdout=inside, stderr=inside,
            start_new_session=True, cwd=folder, env=env,
        )
        os.close(inside)
        self.shown = ""
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        self.process = {"foreground": {"pid": self.shell.pid, "name": shell, "path": f"/bin/{shell}", "argv0": f"-{shell}"}}

    def read(self):
        """Read all the shell prints, as Rex does. A shell waits for that before it shows its prompt."""
        while True:
            try:
                text = os.read(self.terminal, 4096)
            except OSError:  # Linux raises this when the shell has ended
                return
            if not text:
                return
            self.shown += text.decode(errors="replace")

    def read_until(self, text, seconds=20):
        """Wait until the terminal has shown the text."""
        end = time.monotonic() + seconds
        while text not in self.shown:
            if time.monotonic() > end:
                raise AssertionError(f"no {text!r} in {self.shown!r}")
            time.sleep(0.05)

    def type(self, text):
        os.write(self.terminal, text.encode())

    def as_json(self):
        return json.dumps(self.process)

    def close(self):
        self.shell.kill()
        self.reader.join(5)
        os.close(self.terminal)
        self.shell.wait()
