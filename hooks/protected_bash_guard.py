#!/usr/bin/env python3
"""PreToolUse hook: refuse any Bash or Monitor command that names a protected folder.

Why: a Read(...) deny rule covers Claude's file tools and, in a shell
command Claude Code can analyze, only redirection targets and the file
commands it recognizes (such as cat, head and tail). It misses a script or
a command that reads files without naming them, and sessions run in auto
or bypass mode. A hook that exits 2 blocks the call in every permission
mode.

Rule: every [[protected]] entry in every profile the registry lists (see
lib/pdlc_profile.py) is checked. A Bash or Monitor call (both run a shell
command) is refused when its command contains the entry's needle (any
case), expands or assigns its variable ($VAR, ${VAR}, ${#VAR}, ${!VAR}, VAR=,
VAR+=), or prints it (printenv VAR, declare -p VAR, env | grep VAR). Naming
the variable alone, as in `grep -rn VAR src/`, is allowed so builders can
read the code. Every other call is allowed. It does not catch a script that
opens the folder, or looks the variable up, by itself, or every way to print
a variable (`env > file`); it stops the casual `ls` or `cat`.

Fails closed. Claude Code blocks only on exit 2; any other non-zero exit lets
the call run. So an old interpreter, a failed import, unreadable input, or a
broken registry or profile all exit 2 with a message. Keep the top-level
syntax valid on old Python 3 (no newer syntax before the version check), so
the check below can run; newer code lives in lib/pdlc_profile.py.

Installed twice: the plugin's hooks/hooks.json, and a user-level copy in
~/.claude/hooks/pdlc/hooks/ (with lib/ beside it) that settings files call
through an absolute Python 3.11+ path. `wf-init --install-guard` makes the
copy; `wf-check` tests both.
"""

import sys

GUARD = "protected-folder guard"
SHELL_TOOLS = ("Bash", "Monitor")

if sys.version_info < (3, 11):
    sys.stderr.write(
        "%s needs Python 3.11 or later, found %d.%d; call blocked. "
        "Point the hook command at a Python 3.11+ interpreter.\n" % ((GUARD,) + tuple(sys.version_info[:2]))
    )
    sys.exit(2)

try:
    import json
    import os
    import re

    sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
    import pdlc_profile
except BaseException as error:  # SystemExit included: a guard that cannot load must block
    sys.stderr.write("%s failed to load, call blocked: %s: %s\n" % (GUARD, type(error).__name__, error))
    sys.exit(2)


# Commands that print variables by name, or print them all into a pipe. The
# {0,200} and the lookbehinds keep the search fast on a long command.
PRINTERS = (
    re.compile(r"\bprintenv\b|(?<![\w.-])(?:declare|typeset|export|readonly)\s+(?:-\w+\s+)*-\w*p", re.IGNORECASE),
    re.compile(
        r"(?<![\w.-])(?:env\b[^\n;|]{0,200}|(?:set|declare|typeset|export|readonly)(?:\s+-\w+)*)"
        r"(?:[\s\\;)}]|\d?>&\d)*\|",  # what may stand before the pipe: 2>&1, a closing ) or ; }, a split line
        re.IGNORECASE,
    ),
)


def uses_variable(name, command):
    """Whether command expands, assigns or prints $name, not just names it."""
    quoted = re.escape(name)
    if re.search(r"\$\{?[#!]?%s\b|\b%s\+?=" % (quoted, quoted), command, re.IGNORECASE):
        return True
    named = re.compile(r"\b%s\b" % quoted, re.IGNORECASE)
    first = [printer.search(command) for printer in PRINTERS]
    return any(match and named.search(command, match.end()) for match in first)


def refusal(entry, command):
    """The refusal message if the command touches this entry, else None."""
    if entry.needle is not None and entry.needle.casefold() in command.casefold():
        what = "contains %r" % entry.needle
    elif entry.variable is not None and uses_variable(entry.variable, command):
        what = "uses $%s" % entry.variable
    else:
        return None
    message = "Refused: this command names a protected folder (it %s, listed in %s)." % (what, entry.source)
    return message + (" " + entry.message if entry.message else "")


def main():
    try:
        call = json.load(sys.stdin)
        if call.get("tool_name") not in SHELL_TOOLS:
            return 0
        command = str((call.get("tool_input") or {}).get("command", ""))
        entries = pdlc_profile.protected_entries(pdlc_profile.load_registry())
        for entry in entries:
            message = refusal(entry, command)
            if message is not None:
                print(message, file=sys.stderr)
                return 2
        return 0
    except pdlc_profile.ProfileError as error:
        print(
            "%s: %s Every Bash call is blocked until this is fixed; "
            "fix it from a plain terminal, since a blocked Bash tool cannot." % (GUARD, error),
            file=sys.stderr,
        )
        return 2


def run():
    """main(), with anything that escapes it turned into exit 2: bad input,
    any other error, and one raised by an except clause itself, as when
    pdlc_profile has no usable ProfileError. A broken guard must block."""
    try:
        return main()
    except BaseException as error:
        try:
            sys.stderr.write("%s failed, call blocked: %s: %s\n" % (GUARD, type(error).__name__, error))
        except BaseException:
            pass
        return 2


if __name__ == "__main__":
    sys.exit(run())
