#!/usr/bin/env python3
"""SessionStart hook: print the session's workflow-rules.md into context.

Why: agent files are the system prompt and survive /clear and compaction; a
file an agent reads does not. Claude Code adds a SessionStart hook's plain
stdout (exit 0) to context, so this runs on startup, resume, clear, compact
and fork and prints the project's hard rules each time.

What it prints, always on stdout as UTF-8 with exit 0 and never a traceback:
- inside a profile's roots: a header line, then workflow-rules.md;
- rules over 9,000 characters: one line naming the file and its size, so the
  rules never arrive cut short (Claude Code caps hook output at 10,000
  characters and shows only a preview past that);
- any failure (old Python, a broken registry, profile or rules file, bad
  input): one line naming the problem and what to do;
- outside every profile, or with no registry: nothing.

When CLAUDE_PLUGIN_DATA is set (Claude Code sets it for plugin hooks), it
appends one JSON line per run to session-start.log there: when and where the
session started, its source, agent_type, id and title, and the path of its
transcript. `wf-start --resume` finds a role's last conversation in it, and a
live check can confirm the hook fires under --agent.

The top-level syntax stays valid on old Python 3 so the version check can run.
"""

import sys

if sys.version_info < (3, 11):
    sys.stdout.write(
        "pdlc: print_rules needs Python 3.11 or later, found %d.%d, so the project rules were not loaded. "
        "Put a Python 3.11+ python3 first on Claude Code's PATH.\n" % tuple(sys.version_info[:2])
    )
    sys.exit(0)

LOG_FILE = "session-start.log"
BUG = "this is a pdlc bug and the project rules were not loaded; report this line."


def emit(text):
    """Write text to stdout as UTF-8, whatever the locale says."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8", "replace"))
    sys.stdout.flush()


def failure(text):
    """One failure line; a newline inside error text would make it two."""
    return "pdlc: %s\n" % " ".join(text.splitlines())


def unexpected(error):
    """The line for an error nothing anticipated: name it and say what to do."""
    return failure("print_rules failed: %s: %s; %s" % (type(error).__name__, error, BUG))


lib = "the plugin's lib folder"
try:
    import json
    import os
    import stat
    import time

    lib = os.path.normpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
    sys.path.insert(0, lib)
    import pdlc_profile
except BaseException as error:  # print one line, never a traceback
    emit(
        failure(
            "print_rules failed to load: %s: %s; check that %s/pdlc_profile.py exists and loads with %s."
            % (type(error).__name__, error, lib, sys.executable)
        )
    )
    sys.exit(0)


def log_start(call):
    folder = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not folder:
        return
    entry = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": call.get("source"),
        "agent_type": call.get("agent_type"),
        "cwd": call.get("cwd"),
        "session_id": call.get("session_id"),
        "session_title": call.get("session_title"),
        "transcript_path": call.get("transcript_path"),
    }
    try:
        os.makedirs(folder, exist_ok=True)
        # O_NONBLOCK: opening a FIFO with no reader fails at once instead of hanging.
        fd = os.open(os.path.join(folder, LOG_FILE), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NONBLOCK, 0o644)
        with open(fd, "a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError:
        pass  # the rules matter more than the log


def rules_output(cwd):
    profile = pdlc_profile.find_profile(cwd, pdlc_profile.load_registry())
    if profile is None:
        return ""
    path = profile.path / pdlc_profile.RULES_FILE
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):  # a FIFO or device would hang the read
            return failure("cannot read %s: not a regular file" % path)
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return failure("cannot read %s: %s" % (path, error))
    if len(text) > pdlc_profile.RULES_LIMIT:
        return (
            "pdlc: %s is %s characters, over the %s this hook prints; read it in full before anything else.\n"
            % (path, format(len(text), ","), format(pdlc_profile.RULES_LIMIT, ","))
        )
    if not text.endswith("\n"):
        text += "\n"
    return "pdlc: project rules from %s\n\n%s" % (path, text)


def main():
    try:
        call = json.load(sys.stdin)
        log_start(call)
        output = rules_output(call["cwd"])
    except pdlc_profile.ProfileError as error:
        output = failure(str(error))
    except Exception as error:
        output = unexpected(error)
    emit(output)
    return 0


def run():
    """Never block a session or print a traceback: anything main lets escape becomes one line."""
    try:
        return main()
    except BaseException as error:
        try:
            emit(unexpected(error))
        except BaseException:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(run())
